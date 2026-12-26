#!/usr/bin/env python3
"""Cavalier MFD HTTP Server (Python 3 stdlib, loopback 127.0.0.1:5845).

Serves the Cavalier glass-cockpit Multi-Function Display web + phone PWA and
JSON API backed by SQLite, salted PBKDF2 PIN auth, live Brand Preflight Engine,
and live integrations with Diffuser, Diffuser OpenAI Gateway, Nod, Thaladex,
and Streamline.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import stat
import http.cookies
import json
import mimetypes
import os
import re
import secrets
import signal
import sys
import threading
import time
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .db import CavalierDB, utc_now
from .integrations import (
    get_arena_summary,
    trigger_arena_run,
    CARTRIDGE_CATALOG,
    build_cavalier_system_prompt,
    call_cavalier_chat,
    get_nod_live_chat_state,
    call_gateway_chat,
    compute_mfd_status,
    get_comms_provenance,
    get_diffuser_jobs,
    get_thaladex_cavalier_snapshot,
    get_thaladex_memory_graph,
    search_thaladex,
)
from . import apps_deck
from .preflight import check_reply_playbook, normalize_attachments, run_preflight
from . import playbook_hub
from . import oss_worker_routes
from . import social_platforms
from . import fleet_vitals
from . import focus_hub
from . import hunts_hub
from . import laya_gate
from . import morning_brief
from . import updates_hub
from . import integrations as _integrations
from . import nod_bridge as _nod_bridge
from .automations_hub import AutomationLoopWorker, AutomationsHub
from .runbook_health import RunbookHealthEvaluator
from .schedule_audit import ScheduleAuditor
from .schedule_preview import SchedulePreviewer
from .cli_agents import CliAgentEngine
from .receipts_audit import CliReceiptsAuditor
from .mission_preflight import MissionPreflightChecker
from .evidence_composer import EvidenceComposer, build_palette_index
from .power_hub import NODE_ID_RE as _POWER_NODE_RE, PowerHub
from .preflight_diff import SocialPreflightDiffer
from .queue_audit import SocialQueueAuditor
from .readiness_digest import ReadinessDigestBuilder
from .fleet_runway import FleetRunwayEvaluator
from ..core.investigator import extract_allowed_urls
from .nod_bridge import (
    decide_nod_approval,
    get_nod_workspace_bundle,
    list_nod_approvals,
    nod_api,
    probe_laya_and_n8n,
    thaladex_mcp_call,
)
from .social_engine import ShakerWorker, call_x_bridge, draft_delta_reply_with_cava, get_window_override, is_nl_awake, probe_x_bridge, proof_reply_with_cava, read_x_bridge_token, set_window_override, generate_branded_slide_for_post, score_and_angle_scout_items

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = Path(os.environ.get("CAVALIER_UI_DIR", str(BASE_DIR.parent / "ui")))
DEFAULT_DB_PATH = Path(os.environ.get("CAVALIER_DB_PATH", str(BASE_DIR / "data" / "cavalier.db")))
DEFAULT_PIN_JSON = Path(os.environ.get("CAVALIER_PIN_FILE", "data/config/pin.json"))
DEFAULT_PIN_REF = Path(os.environ.get("CAVALIER_PIN_REF_FILE", "data/operator_pin.txt"))
DEFAULT_MEDIA_DIR = Path(os.environ.get("CAVALIER_MEDIA_DIR", "data/media"))
NO_CACHE_STATIC_PATHS = frozenset({"/", "/index.html", "/sw.js", "/manifest.json"})


def _configured_media_dirs(primary: Path) -> list[Path]:
    dirs: list[Path] = [primary]
    for raw in os.environ.get("CAVALIER_EXTRA_MEDIA_DIRS", "").split(":"):
        part = raw.strip()
        if part:
            p = Path(part).expanduser()
            if p not in dirs:
                dirs.append(p)
    fallback = os.environ.get("CAVALIER_FALLBACK_MEDIA_DIR", "").strip()
    if fallback:
        fp = Path(fallback).expanduser()
        if fp not in dirs:
            dirs.append(fp)
    return dirs


def _find_media_file(fname: str, primary: Path) -> Path | None:
    for mdir in _configured_media_dirs(primary):
        try:
            root = mdir.resolve()
            leaf = root / fname
            if leaf.is_symlink():
                continue
            target = leaf.resolve()
            if target.is_relative_to(root) and target.is_file():
                return target
        except OSError:
            continue
    return None

COOKIE_NAME = "cavalier_session"
SESSION_TTL_SECS = 12 * 3600
PBKDF2_ITERATIONS = 200_000

# Live stream and Mission Timeline tuning
STREAM_CYCLE_SECS = 22.0      # close each SSE cycle well before Beacon's 30s proxy timeout
STREAM_TICK_SECS = 4.0        # delta check cadence
STREAM_KEEPALIVE_SECS = 12.0  # comment keepalive cadence
STREAM_RETRY_MS = 2500        # EventSource reconnect delay after a clean cycle close
NOD_TIMELINE_TTL_SECS = 45.0
STREAM_CLIENT_GONE = (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError, OSError)

# action -> (kind, title, tone, bay). kind drives the drawer filter chips.
AUDIT_EVENT_MAP: dict[str, tuple[str, str, str, str]] = {
    "HALT_ENGAGED": ("system", "HALT engaged", "fail", "system"),
    "HALT_RELEASED": ("system", "HALT released", "pass", "system"),
    "COMMS_INGEST": ("approval", "New Comms item needs approval", "brass", "comms"),
    "COMMS_STAGED": ("approval", "Comms approved and staged", "pass", "comms"),
    "COMMS_HELD": ("approval", "Comms item held", "warn", "comms"),
    "COMMS_DISMISSED": ("approval", "Comms item dismissed", "neutral", "comms"),
    "COMMS_PENDING": ("approval", "Comms item back to pending", "neutral", "comms"),
    "COMMS_EDIT": ("approval", "Comms draft edited", "neutral", "comms"),
    "DISPATCH_STAGED": ("approval", "Dispatch staged (dry run)", "brass", "dispatch"),
    "DISPATCH_CANCELLED": ("approval", "Dispatch cancelled", "neutral", "dispatch"),
    "SOCIAL_SHAKER_QUEUE": ("approval", "Approved into Shaker queue", "brass", "social"),
    "SOCIAL_POST_NOW": ("approval", "Post Now approved", "brass", "social"),
    "SOCIAL_HOLD": ("approval", "Pulled back from Shaker", "warn", "social"),
    "SOCIAL_SHIPPING": ("social", "Shaker shipping post", "brass", "social"),
    "SOCIAL_THREAD_SHIPPING": ("social", "Shaker shipping thread", "brass", "social"),
    "SOCIAL_SHIPPED": ("social", "Post shipped to X", "pass", "social"),
    "SOCIAL_THREAD_SHIPPED": ("social", "Thread shipped to X", "pass", "social"),
    "SOCIAL_HELD_SAFE": ("social", "Shaker paused safely", "warn", "social"),
    "SOCIAL_AUTO_DISCOVER": ("social", "Auto-Scout sweep", "neutral", "social"),
    "SOCIAL_AUTO_DISCOVER_SKIP": ("social", "Auto-Scout sweep skipped", "warn", "social"),
    "SOCIAL_AUTO_DISCOVER_PAUSED": ("social", "Auto-Scout paused", "warn", "social"),
    "SOCIAL_SCOUT": ("social", "Scout sweep", "neutral", "social"),
    "SOCIAL_INGEST": ("social", "Social items ingested", "neutral", "social"),
    "SOCIAL_BULK_ARCHIVE": ("social", "Bulk archive", "neutral", "social"),
    "SOCIAL_SAVED": ("social", "Draft saved", "neutral", "social"),
    "SOCIAL_PROOFED": ("social", "Draft proofed", "neutral", "social"),
    "SOCIAL_DELTA_DRAFT": ("social", "Reply drafted", "neutral", "social"),
    "SOCIAL_GENERATE_SLIDE": ("social", "Slide rendered", "neutral", "social"),
    "SOCIAL_MEDIA_UPLOAD": ("social", "Media uploaded", "neutral", "social"),
    "SOCIAL_THREAD_REORDER": ("social", "Thread reordered", "neutral", "social"),
    "SOCIAL_NICHES_UPDATE": ("social", "Scout niches updated", "neutral", "social"),
    "SOCIAL_SESSION_CHECK": ("social", "X login checked", "neutral", "social"),
    "SOCIAL_SYNC_LIVE_X": ("social", "Live X posts synced", "neutral", "social"),
    "SOCIAL_SHAKER_TOGGLE": ("social", "Shaker armed state changed", "neutral", "social"),
    "CARTRIDGE_SELECT": ("system", "Cartridge selected", "neutral", "system"),
    "MEMORY_TEACH": ("system", "Memory taught", "neutral", "memory"),
    "MEMORY_BLOCK_SET": ("system", "Memory block updated", "neutral", "memory"),
    "CLEAR_SAMPLES": ("system", "Onboarding samples cleared", "neutral", "comms"),
    "N8N_WORKFLOW_TRIGGER": ("system", "n8n workflow trigger", "brass", "system"),
    "HUD_DIRECT": ("system", "Cavalier directed the HUD", "neutral", "system"),
    "HUD_CLEAR": ("system", "HUD returned to the operator", "neutral", "system"),
    "GITHUB_TRIAGE_STAGED": ("approval", "GitHub reply staged for approval", "brass", "comms"),
    "HUNT_UPSERT": ("social", "Hardware prospect filed", "neutral", "social"),
    "HUNT_UPDATE": ("social", "Hardware prospect updated", "neutral", "social"),
    "HUNT_SCHEDULE": ("system", "Morning hunt schedule changed", "neutral", "social"),
    "HUNT_RUN": ("system", "Morning hunt started", "brass", "social"),
    "HUNT_RUN_BLOCKED": ("system", "Morning hunt blocked by HALT", "warn", "social"),
    "BRIEF_PROJECT": ("system", "Morning Command Brief projected", "neutral", "system"),
}


# ---- v41 REQ-31: Live HUD Director ----
# Cavalier (via the loopback X bridge MCP tools) can choose what the operator sees on the glass
# stage. Directives are strictly presentational: nothing here approves, queues, posts, triggers
# n8n or touches HALT. Every incoming string is sanitized server-side before it is stored or
# broadcast over /api/stream.
HUD_ACTIONS = ("present", "focus_node", "show_card", "show_media", "clear")
HUD_SURFACES = ("stage", "social", "studio", "fleet", "apps", "memory", "deck", "chat")
HUD_SUBTABS = ("inbox", "scout", "studio", "queue", "shipped")
HUD_WING_TABS = ("studio", "approvals", "telemetry", "apps")
HUD_NODES = ("echo", "nuc", "a15", "colab", "columbus")
HUD_CARD_KINDS = ("brief", "telemetry", "compare", "decision", "spotlight")
HUD_TONES = ("cyan", "emerald", "amber", "rose")
HUD_MEDIA_EXTS = (".png", ".jpg", ".jpeg", ".webp")
HUD_HISTORY_MAX = 8
HUD_MAX_LIST = 6
DEFAULT_MEDIA_DIR = Path(os.environ.get("CAVALIER_MEDIA_DIR", "data/media"))

_HUD_DASH_RE = re.compile("[\u2010\u2011\u2012\u2013\u2014\u2015\u2212]")
_HUD_CTRL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]")
_HUD_SECRET_RES = (
    re.compile(r"(?i)\b(?:bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"(?i)\b(?:password|passwd|pwd|secret|token|api[_-]?key|apikey|pin)\s*[:=]\s*\S+"),
    re.compile(r"\b(?:sk|pk|rk|ghp|gho|ghu|ghs|ghr|xox[abprs]|hf|glpat)[-_][A-Za-z0-9_-]{10,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{12,}"),
    re.compile(r"\bAKIA[0-9A-Z]{12,}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}(?:\.[A-Za-z0-9_-]+)?"),
    re.compile(r"\b(?=[A-Za-z0-9_-]*\d)(?=[A-Za-z0-9_-]*[A-Za-z])[A-Za-z0-9_-]{32,}\b"),
)
_HUD_IPV6_RE = re.compile(
    r"(?i)(?<![\w:])(?:(?:[0-9a-f]{1,4}:){5,7}[0-9a-f]{1,4}|(?:[0-9a-f]{1,4}:){1,6}:(?:[0-9a-f]{1,4}(?::[0-9a-f]{1,4})*)?|::1)(?![\w:])"
)
_HUD_IPV4_RE = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?:/\d{1,2})?(?![\d.])")
_HUD_HOSTPORT_RE = re.compile(r"(?i)\blocalhost(?::\d{1,5})?\b")
_HUD_PORT_RE = re.compile(r"(?:\[redacted\])?:\d{4,5}\b")
_HUD_PORTWORD_RE = re.compile(r"(?i)\bports?\s*#?\s*\d{2,5}\b")
_HUD_PATH_RE = re.compile(r"(?<![\w.:/])(?:~|\.{1,2})?/(?:[\w.@-]+/)+[\w.@-]*|(?<![\w])[A-Za-z]:\\[^\s]+")
_HUD_SPACE_RE = re.compile(r"[ \t\r\f\v]+")


def hud_clean(raw: Any, max_len: int, multiline: bool = False) -> str:
    """Sanitize one agent-supplied HUD string for human eyes (never trust the caller)."""
    if raw is None:
        return ""
    if isinstance(raw, bool):
        s = "yes" if raw else "no"
    elif isinstance(raw, (int, float)):
        s = f"{raw:g}" if isinstance(raw, float) else str(raw)
    else:
        s = str(raw)
    s = s[: max_len * 4]  # bound regex work before scrubbing
    s = _HUD_DASH_RE.sub("-", s)
    s = _HUD_CTRL_RE.sub(" ", s)
    for rx in _HUD_SECRET_RES:
        s = rx.sub("[redacted]", s)
    s = _HUD_PATH_RE.sub("[path]", s)
    s = _HUD_IPV4_RE.sub("[redacted]", s)
    s = _HUD_IPV6_RE.sub("[redacted]", s)
    s = _HUD_HOSTPORT_RE.sub("[redacted]", s)
    s = _HUD_PORT_RE.sub(lambda m: "[redacted]" if m.group(0).startswith("[") else "", s)
    s = _HUD_PORTWORD_RE.sub("port [redacted]", s)
    if multiline:
        lines = [_HUD_SPACE_RE.sub(" ", ln).strip() for ln in s.split("\n")]
        s = "\n".join(ln for ln in lines if ln)
    else:
        s = _HUD_SPACE_RE.sub(" ", s.replace("\n", " ")).strip()
    if len(s) > max_len:
        s = s[: max_len - 3].rstrip() + "..."
    return s


class HudError(ValueError):
    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


def _hud_enum(raw: Any, allowed: tuple[str, ...], field: str, required: bool = True) -> str:
    v = str(raw or "").strip().lower()
    if not v:
        if required:
            raise HudError("missing_" + field, f"{field} is required ({', '.join(allowed)}).")
        return ""
    if v not in allowed:
        raise HudError("invalid_" + field, f"{field} must be one of: {', '.join(allowed)}.")
    return v


def validate_hud_directive(body: dict[str, Any], media_dir: Path) -> dict[str, Any]:
    """Validate + sanitize an incoming directive. Returns the clean, presentational-only payload."""
    if not isinstance(body, dict):
        raise HudError("bad_request", "JSON object expected.")
    action = _hud_enum(body.get("action"), HUD_ACTIONS, "action")
    out: dict[str, Any] = {"action": action, "reason": hud_clean(body.get("reason"), 140)}
    if action == "present":
        surface = _hud_enum(body.get("surface"), HUD_SURFACES, "surface", required=False)
        wing = _hud_enum(body.get("wing_tab"), HUD_WING_TABS, "wing_tab", required=False)
        sub = _hud_enum(body.get("subtab"), HUD_SUBTABS, "subtab", required=False)
        if not surface and not wing:
            raise HudError("missing_surface", "present needs a surface and/or a wing_tab.")
        out.update({"surface": surface, "subtab": sub, "wing_tab": wing})
    elif action == "focus_node":
        out["node_id"] = _hud_enum(body.get("node_id"), HUD_NODES, "node_id")
    elif action == "show_card":
        title = hud_clean(body.get("title"), 80)
        if not title:
            raise HudError("missing_title", "show_card needs a title.")
        kind = _hud_enum(body.get("kind") or "brief", HUD_CARD_KINDS, "kind")
        metrics_in = body.get("metrics") or []
        items_in = body.get("items") or []
        if not isinstance(metrics_in, list) or not isinstance(items_in, list):
            raise HudError("invalid_lists", "metrics and items must be lists.")
        metrics: list[dict[str, str]] = []
        for m in metrics_in[:HUD_MAX_LIST]:
            if not isinstance(m, dict):
                continue
            label, value = hud_clean(m.get("label"), 28), hud_clean(m.get("value"), 18)
            if not label or not value:
                continue
            tone = str(m.get("tone") or "cyan").strip().lower()
            metrics.append({"label": label, "value": value, "unit": hud_clean(m.get("unit"), 10),
                            "tone": tone if tone in HUD_TONES else "cyan"})
        items: list[dict[str, str]] = []
        for it in items_in[:HUD_MAX_LIST]:
            if not isinstance(it, dict):
                continue
            label = hud_clean(it.get("label"), 48)
            if not label:
                continue
            items.append({"label": label, "detail": hud_clean(it.get("detail"), 160),
                          "badge": hud_clean(it.get("badge"), 18)})
        summary = hud_clean(body.get("summary"), 360, multiline=True)
        if not summary and not metrics and not items:
            raise HudError("empty_card", "show_card needs a summary, metrics or items.")
        out.update({"title": title, "kind": kind, "summary": summary, "metrics": metrics, "items": items,
                    "action_hint": hud_clean(body.get("action_hint"), 140)})
    elif action == "show_media":
        fname = str(body.get("filename") or "").strip()
        if (not fname or len(fname) > 128 or "/" in fname or "\\" in fname or ".." in fname
                or fname.startswith(".") or _HUD_CTRL_RE.search(fname)):
            raise HudError("invalid_filename", "filename must be a bare media filename.")
        if Path(fname).suffix.lower() not in HUD_MEDIA_EXTS:
            raise HudError("invalid_filename", "Only png, jpg, jpeg or webp media can be shown.")
        try:
            mdir = media_dir.resolve()
            target = (mdir / fname).resolve()
            ok = str(target).startswith(str(mdir) + os.sep) and target.is_file()
        except OSError:
            ok = False
        if not ok:
            raise HudError("media_not_found", "No such image in Studio media.", status=404)
        out.update({"filename": target.name, "url": f"/api/social/media/{urllib.parse.quote(target.name)}",
                    "caption": hud_clean(body.get("caption"), 160)})
    return out


class HudDirector:
    """Thread-safe holder for the active agent HUD directive + a short history.

    Every change bumps a sequence number and wakes all waiting /api/stream cycles at once, so a
    directive reaches every connected tab in milliseconds rather than on the next status tick.
    """

    def __init__(self) -> None:
        self._cv = threading.Condition()
        self._seq = 0
        self._active: dict[str, Any] | None = None
        self._history: list[dict[str, Any]] = []
        self._events: list[dict[str, Any]] = []  # last few broadcast frames, for stream catch-up

    @property
    def seq(self) -> int:
        with self._cv:
            return self._seq

    def _publish(self, frame: dict[str, Any]) -> dict[str, Any]:
        self._seq += 1
        frame["seq"] = self._seq
        self._events.append(frame)
        del self._events[:-16]
        self._cv.notify_all()
        return frame

    def direct(self, clean: dict[str, Any], source: str) -> dict[str, Any]:
        directive = dict(clean)
        directive["id"] = "HUD-" + secrets.token_hex(4).upper()
        directive["ts"] = utc_now()
        directive["source"] = source
        with self._cv:
            if directive["action"] == "clear":
                self._active = None
            else:
                self._active = directive
                self._history.insert(0, directive)
                del self._history[HUD_HISTORY_MAX:]
            return dict(self._publish({"action": directive["action"], "directive": directive}))

    def clear(self, source: str, reason: str = "") -> dict[str, Any]:
        return self.direct({"action": "clear", "reason": reason}, source)

    def snapshot(self) -> dict[str, Any]:
        with self._cv:
            return {
                "seq": self._seq,
                "active": self._active is not None,
                "directive": dict(self._active) if self._active else None,
                "history": [dict(h) for h in self._history],
            }

    def frames_since(self, seq: int) -> list[dict[str, Any]]:
        with self._cv:
            return [dict(f) for f in self._events if f["seq"] > seq]

    def wait(self, seq: int, timeout: float) -> int:
        """Block until the sequence moves past `seq` or `timeout` elapses; returns the current seq."""
        with self._cv:
            if self._seq == seq and timeout > 0:
                self._cv.wait_for(lambda: self._seq != seq, timeout=timeout)
            return self._seq


def _classify_audit(action: str) -> tuple[str, str, str, str]:
    hit = AUDIT_EVENT_MAP.get(action)
    if hit:
        return hit
    if action.startswith("COMMS_"):
        return ("approval", "Comms " + action[6:].replace("_", " ").lower(), "neutral", "comms")
    if action.startswith("DISPATCH_"):
        return ("approval", "Dispatch " + action[9:].replace("_", " ").lower(), "neutral", "dispatch")
    if action.startswith("NOD_"):
        return ("system", f"Nod {action[4:]} request", "neutral", "dispatch")
    if action.startswith("SOCIAL_"):
        return ("social", action[7:].replace("_", " ").capitalize(), "neutral", "social")
    return ("system", action.replace("_", " ").capitalize() or "Event", "neutral", "system")


def _norm_ts(raw: Any) -> str:
    """Normalize ISO timestamps to YYYY-MM-DDTHH:MM:SSZ so string sort is chronological."""
    s = str(raw or "").strip()
    if len(s) >= 19 and s[4] == "-" and s[10] in ("T", " "):
        return s[:10] + "T" + s[11:19] + "Z"
    return s


_VOLATILE_STATUS_KEYS = frozenset({
    "age_secs", "probed_at", "probed_epoch", "latency_ms", "server_time_utc",
    "nl_now_iso", "nl_clock", "generated_at", "ts",
})


def _status_signature(st: dict[str, Any]) -> str:
    """Change detector for the stream: ignores fields that tick on every probe."""
    def _strip(o: Any) -> Any:
        if isinstance(o, dict):
            return {k: _strip(v) for k, v in o.items() if k not in _VOLATILE_STATUS_KEYS}
        if isinstance(o, list):
            return [_strip(v) for v in o]
        return o
    return json.dumps(_strip(st), sort_keys=True, default=str)


class PinGate:
    """Salted PBKDF2 PIN verifier and HMAC-signed session cookie manager."""

    def __init__(self, pin_json_path: Path, pin_ref_path: Path) -> None:
        self.pin_json_path = pin_json_path
        self.pin_ref_path = pin_ref_path
        self._lock = threading.Lock()
        self._failures: dict[str, tuple[int, float]] = {}
        self._data = self._load_or_init()

    def _hash_pin(self, pin: str, salt_hex: str, iterations: int) -> str:
        dk = hashlib.pbkdf2_hmac(
            "sha256",
            pin.encode("utf-8"),
            bytes.fromhex(salt_hex),
            iterations,
            dklen=32,
        )
        return dk.hex()

    def _load_or_init(self) -> dict[str, Any]:
        env_pin = os.environ.get("CAVALIER_MFD_PIN", "").strip()
        if self.pin_json_path.is_file():
            data = json.loads(self.pin_json_path.read_text(encoding="utf-8"))
            if "session_secret" not in data:
                data["session_secret"] = secrets.token_hex(32)
            return data

        self.pin_json_path.parent.mkdir(parents=True, exist_ok=True)
        raw_pin = env_pin if (env_pin.isdigit() and 4 <= len(env_pin) <= 10) else f"{secrets.randbelow(1_000_000):06d}"
        salt_hex = secrets.token_hex(16)
        hash_hex = self._hash_pin(raw_pin, salt_hex, PBKDF2_ITERATIONS)
        data = {
            "algorithm": "pbkdf2_hmac_sha256",
            "iterations": PBKDF2_ITERATIONS,
            "salt_hex": salt_hex,
            "hash_hex": hash_hex,
            "pin_length": len(raw_pin),
            "session_secret": secrets.token_hex(32),
            "created_at": utc_now(),
        }
        fd = os.open(str(self.pin_json_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.write("\n")
        os.chmod(self.pin_json_path, 0o600)

        if not env_pin:
            self.pin_ref_path.parent.mkdir(parents=True, exist_ok=True)
            fd2 = os.open(str(self.pin_ref_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd2, "w", encoding="utf-8") as f2:
                f2.write("Cavalier MFD Operator PIN (0600, do not share or commit)\n")
                f2.write(f"PIN={raw_pin}\n")
            os.chmod(self.pin_ref_path, 0o600)
        return data

    @property
    def pin_length(self) -> int:
        return int(self._data.get("pin_length", 6))

    def verify_pin(self, pin: str, client_key: str) -> tuple[bool, str]:
        now = time.monotonic()
        with self._lock:
            fails, until = self._failures.get(client_key, (0, 0.0))
            if until > now:
                wait = int(until - now) + 1
                return False, f"Rate limited. Retry in {wait}s."

        candidate = (pin or "").strip()
        env_pin = os.environ.get("CAVALIER_MFD_PIN", "").strip()
        if env_pin:
            ok = hmac.compare_digest(candidate, env_pin)
        else:
            salt_hex = str(self._data.get("salt_hex") or self._data.get("salt") or "")
            expected_hex = str(self._data.get("hash_hex") or self._data.get("hash") or "")
            if salt_hex and expected_hex:
                calc = self._hash_pin(candidate, salt_hex, int(self._data.get("iterations") or PBKDF2_ITERATIONS))
                ok = hmac.compare_digest(calc, expected_hex)
            else:
                ok = False

        with self._lock:
            if ok:
                self._failures.pop(client_key, None)
                return True, ""
            fails, _ = self._failures.get(client_key, (0, 0.0))
            fails += 1
            cooldown = now + 15.0 if fails >= 8 else 0.0
            self._failures[client_key] = (fails if fails < 8 else 0, cooldown)
        return False, "Invalid operator PIN."

    def create_session_token(self) -> str:
        exp = int(time.time()) + SESSION_TTL_SECS
        nonce = secrets.token_hex(12)
        payload = f"{exp}.{nonce}"
        sig = hmac.new(
            self._data["session_secret"].encode("utf-8"),
            payload.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return f"{payload}.{sig}"

    def verify_session_token(self, token: str | None) -> bool:
        if not token or token.count(".") != 2:
            return False
        exp_s, nonce, sig = token.split(".", 2)
        try:
            exp = int(exp_s)
        except ValueError:
            return False
        if exp < int(time.time()):
            return False
        payload = f"{exp_s}.{nonce}"
        expected = hmac.new(
            self._data["session_secret"].encode("utf-8"),
            payload.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(sig, expected)


class CavalierApp:
    def __init__(self, db_path: Path, pin_json_path: Path, pin_ref_path: Path, static_dir: Path) -> None:
        from ..core.config import load_persona
        from ..core.metrics import MetricsLogger
        self.db = CavalierDB(db_path)
        self.chat_jobs: dict[str, dict[str, Any]] = {}
        self.chat_jobs_lock = threading.Lock()
        self.pin_gate = PinGate(pin_json_path, pin_ref_path)
        self.static_dir = static_dir
        self._nod_tl_lock = threading.Lock()
        self._nod_tl_items: list[dict[str, Any]] = []
        self._nod_tl_at = float("-inf")
        self._nod_tl_busy = False
        self.stream_cycle_secs = STREAM_CYCLE_SECS
        self.stream_tick_secs = STREAM_TICK_SECS
        self.stream_keepalive_secs = STREAM_KEEPALIVE_SECS
        self.hud = HudDirector()
        self.brief_slow_jobs: dict[str, Any] | None = None
        self.media_dir = DEFAULT_MEDIA_DIR
        self.persona = load_persona()
        self.metrics = MetricsLogger(
            db_path,
            persona=self.persona,
            markdown_log_path=(Path(os.environ["CAVALIER_METRICS_LOG_PATH"]) if os.environ.get("CAVALIER_METRICS_LOG_PATH", "").strip() else None),
        )
        self.automations = AutomationsHub(self.db)
        self.schedule_previewer = SchedulePreviewer(self.db)
        self.schedule_auditor = ScheduleAuditor(self.db)
        self.runbook_health = RunbookHealthEvaluator(self.db)
        self.power_hub = PowerHub(self.db)
        self.cli_agents = CliAgentEngine(self.db, power_hub=self.power_hub)
        self.receipts_auditor = CliReceiptsAuditor(
            self.db,
            self.cli_agents,
            media_dir_provider=lambda: self.media_dir,
            include_env_media_dirs=True,
        )
        self.mission_preflight = MissionPreflightChecker(self.db, self.cli_agents)
        self.evidence_composer = EvidenceComposer(self.db)
        self.queue_auditor = SocialQueueAuditor(self.db, media_dir=self.media_dir, persona=self.persona)
        self.fleet_runway = FleetRunwayEvaluator(self.db)
        self.preflight_differ = SocialPreflightDiffer(self.db, media_dir=self.media_dir, persona=self.persona)
        self.readiness_digest = ReadinessDigestBuilder(
            self.db,
            fleet_runway=self.fleet_runway,
            schedule_auditor=self.schedule_auditor,
            runbook_health=self.runbook_health,
            receipts_auditor=self.receipts_auditor,
        )

    def enrich_comms_item(self, item: dict[str, Any]) -> dict[str, Any]:
        pf = run_preflight(
            text=item.get("draft_text", ""),
            platform=item.get("platform", "x"),
            attachments=item.get("attachments", []),
            context_type=item.get("context_type", "general"),
        )
        prov = get_comms_provenance(item.get("provenance_tags") or [], item.get("source_body") or "")
        out = dict(item)
        out["preflight"] = pf
        out["provenance"] = prov
        return out

    # ---- Shared live status snapshot (used by /api/status and /api/stream) ----
    def status_snapshot(self, force: bool = False) -> dict[str, Any]:
        halted, halt_reason, _ = self.db.is_halted()
        pending = self.db.count_pending_comms()
        cart = self.db.get_state("active_cartridge", "diffuser/qwen3-8b")
        status_data = compute_mfd_status(halted, halt_reason, pending, cart, force=force)
        status_data["social_counts"] = self.db.count_social_badges()
        status_data["nl"] = is_nl_awake()
        status_data["shaker_armed"] = self.db.get_state("social_shaker_armed", "1") == "1"
        try:
            ov = get_window_override()
        except Exception:
            ov = {"active": False, "override_until_utc": None, "remaining_seconds": 0, "remaining_secs": 0}
        status_data["window_override"] = ov
        status_data["social"] = {"window_override": ov, "shaker_armed": status_data["shaker_armed"]}
        from ..core.config import load_persona, public_persona_view
        status_data["persona"] = public_persona_view(load_persona())
        return status_data

    # ---- Mission Timeline (read-only aggregation of real events) ----
    def _nod_timeline_items(self) -> list[dict[str, Any]]:
        """Return cached Nod run/task events instantly; refresh in the background when stale.
        Never blocks the caller on Nod, so /api/timeline stays well under 200ms."""
        now = time.monotonic()
        with self._nod_tl_lock:
            items = list(self._nod_tl_items)
            stale = (now - self._nod_tl_at) > NOD_TIMELINE_TTL_SECS
            start = stale and not self._nod_tl_busy
            if start:
                self._nod_tl_busy = True
        if start:
            threading.Thread(target=self._refresh_nod_timeline, name="nod-timeline", daemon=True).start()
        return items

    def _refresh_nod_timeline(self) -> None:
        out: list[dict[str, Any]] = []
        try:
            st_t, tasks = nod_api("GET", "/api/tasks", timeout=4.0)
            if st_t == 200 and isinstance(tasks, list):
                for t in tasks[:20]:
                    if not isinstance(t, dict):
                        continue
                    status = str(t.get("status") or "")
                    tone = {"done": "pass", "needs_you": "brass", "failed": "fail", "error": "fail", "cancelled": "neutral"}.get(status, "neutral")
                    out.append({
                        "id": f"nod-task-{t.get('id')}",
                        "ts": _norm_ts(t.get("updatedAt") or t.get("createdAt") or ""),
                        "kind": "approval" if status == "needs_you" else "system",
                        "title": f"Nod task: {str(t.get('title') or 'Untitled')[:90]}",
                        "detail": status.replace("_", " ") or "task",
                        "bay": "dispatch",
                        "item_id": str(t.get("id") or ""),
                        "tone": tone,
                    })
            st_r, runs = nod_api("GET", "/api/schedule-runs", timeout=4.0)
            if st_r == 200 and isinstance(runs, dict) and isinstance(runs.get("runs"), list):
                for r in runs["runs"][:20]:
                    if not isinstance(r, dict):
                        continue
                    status = str(r.get("status") or "done")
                    tone = "fail" if status in ("failed", "error") else ("pass" if status in ("done", "success", "completed") else "neutral")
                    out.append({
                        "id": f"nod-run-{r.get('id')}",
                        "ts": _norm_ts(r.get("createdAt") or r.get("startedAt") or ""),
                        "kind": "system",
                        "title": f"Nod run: {str(r.get('title') or r.get('scheduleTitle') or 'schedule')[:90]}",
                        "detail": status,
                        "bay": "dispatch",
                        "item_id": str(r.get("id") or ""),
                        "tone": tone,
                    })
        except Exception:
            out = []
        with self._nod_tl_lock:
            if out or not self._nod_tl_items:
                self._nod_tl_items = out
            self._nod_tl_at = time.monotonic()
            self._nod_tl_busy = False

    def build_timeline(self, limit: int = 40) -> list[dict[str, Any]]:
        lim = max(1, min(int(limit), 120))
        src = self.db.timeline_sources(lim)
        events: list[dict[str, Any]] = []
        shipped_ids = {str(r["id"]) for r in src["shipped"]}
        for r in src["shipped"]:
            is_thread = str(r.get("kind") or "") == "thread"
            events.append({
                "id": f"ship-{r['id']}",
                "ts": _norm_ts(r.get("ts") or ""),
                "kind": "social",
                "title": "Thread shipped to X" if is_thread else "Post shipped to X",
                "detail": str(r.get("live_url") or "Shipped via Shaker"),
                "bay": "social",
                "item_id": str(r["id"]),
                "tone": "pass",
            })
        for r in src["mentions"]:
            handle = str(r.get("author_handle") or "").strip() or "someone"
            snippet = " ".join(str(r.get("source_text") or "").split())[:120]
            events.append({
                "id": f"mention-{r['id']}",
                "ts": _norm_ts(r.get("ts") or ""),
                "kind": "social",
                "title": f"Mention from {handle}",
                "detail": snippet,
                "bay": "social",
                "item_id": str(r["id"]),
                "tone": "brass",
            })
        for r in src["audit"]:
            action = str(r.get("action") or "")
            target = str(r.get("target_id") or "")
            if action in ("SOCIAL_SHIPPED", "SOCIAL_THREAD_SHIPPED") and target in shipped_ids:
                continue  # the shipped social row already carries the live URL
            kind, title, tone, bay = _classify_audit(action)
            events.append({
                "id": f"audit-{r['id']}",
                "ts": _norm_ts(r.get("ts") or ""),
                "kind": kind,
                "title": title,
                "detail": str(r.get("detail") or "")[:160],
                "bay": bay,
                "item_id": target,
                "tone": tone,
                "action": action,
            })
        events.extend(self._nod_timeline_items())
        events.sort(key=lambda e: e.get("ts") or "", reverse=True)
        return events[:lim]


def _focus_bridge_post(path: str) -> bool:
    """Loopback bridge may create or complete a daily goal. Lane edits stay on the PIN session."""
    if path == "/api/focus/goals":
        return True
    parts = [seg for seg in path.split("/") if seg]
    return (
        len(parts) == 5
        and parts[0] == "api"
        and parts[1] == "focus"
        and parts[2] == "goals"
        and parts[3].isdigit()
        and parts[4] == "update"
    )


class BadArg(ValueError):
    """A request argument could not be parsed; answered as HTTP 400."""


def arg_int(raw: Any, default: int, lo: int, hi: int, name: str) -> int:
    """Parse an optional integer argument, clamp it, and raise BadArg on junk (never a 500)."""
    if raw is None or raw == "" or raw is False:
        return default
    if isinstance(raw, bool):
        raw = int(raw)
    try:
        val = int(float(raw)) if isinstance(raw, (int, float)) else int(str(raw).strip())
    except (TypeError, ValueError, OverflowError):
        raise BadArg(f"{name} must be a whole number") from None
    return max(lo, min(hi, val))


_NOD_SEG_RE = re.compile(r"^[A-Za-z0-9._~-]+$")


def safe_nod_path(path: str) -> str | None:
    """Map /api/nod/<rest> to Nod's /api/<rest>, refusing dot segments and encoded separators."""
    rest = path[len("/api/nod/"):]
    if not rest:
        return None
    segs = rest.split("/")
    for seg in segs:
        if not seg or seg in (".", "..") or not _NOD_SEG_RE.fullmatch(seg):
            return None
    return "/api/" + "/".join(segs)


def client_key_from_headers(headers: Any, peer: str) -> str:
    """Rate-limit key for PIN attempts.

    v47 audit: the old code trusted the FIRST X-Forwarded-For hop, which any remote client can
    set, so a guesser could rotate fake IPs and never hit the lockout. Beacon (the only proxy in
    front of this loopback server) writes the resolved client into X-Real-IP and appends the real
    peer as the LAST X-Forwarded-For hop, so prefer those. Direct non-loopback peers use the socket.
    """
    if peer not in ("127.0.0.1", "::1"):
        return peer
    real = (headers.get("X-Real-IP") or "").strip()
    if real and len(real) <= 64 and re.fullmatch(r"[0-9A-Fa-f:.]+", real):
        return real
    hops = [h.strip() for h in (headers.get("X-Forwarded-For") or "").split(",") if h.strip()]
    if hops and len(hops[-1]) <= 64:
        return hops[-1]
    return peer


def make_handler(app: CavalierApp) -> type[BaseHTTPRequestHandler]:
    class MFDHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            # Concise structured access log without ever logging cookies, bodies, or PINs
            sys.stderr.write(f"[cavalier-mfd] {self.address_string()} {format % args}\n")

        def parse_request(self) -> bool:
            # v47 audit: one handler instance serves every request on a keep-alive socket, so
            # per-request flags must be reset here or they leak into the next request.
            self._body_consumed = False
            self._responded = False
            self._via_bridge = False
            return super().parse_request()

        def _is_https(self) -> bool:
            proto = (self.headers.get("X-Forwarded-Proto") or "").strip().lower()
            return proto == "https"

        def _client_key(self) -> str:
            return client_key_from_headers(self.headers, self.client_address[0])

        def _get_session_cookie(self) -> str | None:
            raw = self.headers.get("Cookie")
            if not raw:
                return None
            jar = http.cookies.SimpleCookie()
            try:
                jar.load(raw)
            except http.cookies.CookieError:
                return None
            morsel = jar.get(COOKIE_NAME)
            return morsel.value if morsel else None

        def _is_authenticated(self) -> bool:
            return app.pin_gate.verify_session_token(self._get_session_cookie())

        def _send_common_headers(self) -> None:
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", "no-store")
            if self._is_https():
                self.send_header("Strict-Transport-Security", "max-age=31536000; includeSubDomains")

        def _send_json(
            self,
            status: int,
            payload: Any,
            extra_headers: list[tuple[str, str]] | None = None,
        ) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            # v47 audit: an error sent before the request body was read would leave those bytes on
            # the socket and the next keep-alive request would parse garbage. Close instead.
            must_close = self._body_unread()
            if must_close:
                self.close_connection = True
            self._responded = True
            self.send_response(status)
            self._send_common_headers()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            if extra_headers:
                for k, v in extra_headers:
                    self.send_header(k, v)
            if must_close and not any(k.lower() == "connection" for k, _ in (extra_headers or [])):
                self.send_header("Connection", "close")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(raw)

        def _body_unread(self) -> bool:
            if getattr(self, "_body_consumed", False):
                return False
            from ..core.router import _parse_content_length
            ok_f, length = _parse_content_length(self.headers)
            if not ok_f:
                return True
            return length > 0

        def _read_json_body(self) -> dict[str, Any]:
            from ..core.router import _parse_content_length, drain_request_body
            ok_f, length = _parse_content_length(self.headers)
            if not ok_f:
                self.close_connection = True
                raise ValueError("ambiguous_framing")
            if length <= 0:
                self._body_consumed = True
                return {}
            if length > 16 * 1024 * 1024:
                if not drain_request_body(self.rfile, self.headers):
                    self.close_connection = True
                self._body_consumed = True
                raise ValueError("Payload too large")
            raw = self.rfile.read(length)
            if len(raw) != length:
                self.close_connection = True
                self._body_consumed = True
                raise ValueError("incomplete_body")
            self._body_consumed = True
            if not raw:
                return {}
            ctype = (self.headers.get("Content-Type") or "").lower()
            if any(tok in ctype for tok in ("image/", "video/", "multipart/", "application/octet-stream")):
                return {"_raw_bytes": raw}
            parsed = json.loads(raw.decode("utf-8"))
            if not isinstance(parsed, dict):
                raise ValueError("JSON object expected")
            return parsed

        def _has_valid_bridge_token(self) -> bool:
            if self.client_address[0] not in ("127.0.0.1", "::1"):
                return False
            hdr_tok = (self.headers.get("X-Cavalier-Bridge-Token") or "").strip()
            exp_tok = read_x_bridge_token()
            return bool(exp_tok and hdr_tok and hmac.compare_digest(hdr_tok, exp_tok))

        def _has_valid_operator_token(self) -> bool:
            if self.client_address[0] not in ("127.0.0.1", "::1"):
                return False
            hdr_tok = (self.headers.get("X-Cavalier-Operator-Token") or "").strip()
            if not hdr_tok:
                return False
            op_file = Path(os.environ.get("CAVALIER_X_OPERATOR_TOKEN_FILE", "data/config/operator.token"))
            try:
                exp_op = op_file.read_text(encoding="utf-8").strip() if op_file.is_file() else ""
            except OSError:
                exp_op = ""
            br_tok = read_x_bridge_token()
            if not exp_op or (br_tok and hmac.compare_digest(exp_op, br_tok)):
                return False
            return hmac.compare_digest(hdr_tok, exp_op)

        def _require_auth(self) -> bool:
            if not self._is_authenticated():
                self.close_connection = True
                self._send_json(
                    HTTPStatus.UNAUTHORIZED,
                    {"error": "locked", "message": "PIN authentication required"},
                    extra_headers=[("Connection", "close")],
                )
                return False
            return True

        def _serve_static(self, rel_path: str) -> None:
            if rel_path in ("", "/"):
                rel_path = "index.html"
            clean = rel_path.lstrip("/")
            root = app.static_dir.resolve()
            target = (app.static_dir / clean).resolve()
            if not target.is_relative_to(root) or not target.is_file():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
                return
            mime, _ = mimetypes.guess_type(str(target))
            if target.suffix == ".svg":
                mime = "image/svg+xml"
            elif target.suffix == ".json":
                mime = "application/manifest+json"
            elif target.suffix in (".js", ".mjs"):
                mime = "application/javascript; charset=utf-8"
            elif target.suffix == ".css":
                mime = "text/css; charset=utf-8"
            elif target.suffix == ".html":
                mime = "text/html; charset=utf-8"
            data = target.read_bytes()
            canonical_path = "/" + target.relative_to(root).as_posix()
            self.send_response(HTTPStatus.OK)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            if canonical_path in NO_CACHE_STATIC_PATHS:
                self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
                self.send_header("Pragma", "no-cache")
            else:
                self.send_header("Cache-Control", "no-cache")
            if self._is_https():
                self.send_header("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
            self.send_header("Content-Type", mime or "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        def _serve_evidence_brief(self, record_id: str, *, want_sha256: bool = False) -> None:
            """R10-C: Serve scrubbed checksummed Evidence Brief (.md) or companion .sha256."""
            st_b, res_b = app.evidence_composer.build_brief_markdown(record_id)
            if st_b != 200 or not res_b.get("ok"):
                self._send_json(st_b, res_b)
                return
            digest = str(res_b["sha256"])
            if want_sha256:
                raw = bytes(res_b["sha256_bytes"])
                ctype = "text/plain; charset=utf-8"
                fname = str(res_b["sha256_filename"])
            else:
                raw = bytes(res_b["markdown_bytes"])
                ctype = "text/markdown; charset=utf-8"
                fname = str(res_b["filename"])
            safe_fname = re.sub(r"[^A-Za-z0-9._-]", "_", fname)[:96]
            self.send_response(HTTPStatus.OK)
            self._send_common_headers()
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Disposition", f'attachment; filename="{safe_fname}"')
            self.send_header("X-Content-SHA256", digest)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(raw)

        def _serve_receipt_artifact(self, receipt_id: str) -> None:
            """R6-A: Serve PNG/MP4 artifact recorded on a fleet_receipt with magic, size, and SHA-256 checks."""
            rid = str(receipt_id or "").strip()
            if not rid or not re.match(r"^[A-Za-z0-9._-]{1,64}$", rid):
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_receipt_id"})
                return
            rec = app.db.get_fleet_receipt(rid)
            if not rec:
                self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "receipt_not_found"})
                return
            art_name = str(rec.get("artifact_name") or "").strip()
            if not art_name or "/" in art_name or "\\" in art_name or ".." in art_name:
                self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "artifact_not_recorded"})
                return
            target = _find_media_file(art_name, app.media_dir)
            if target is None:
                self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "artifact_file_missing"})
                return

            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
            try:
                fd = os.open(str(target), flags)
            except OSError:
                self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "artifact_open_failed"})
                return

            try:
                st = os.fstat(fd)
                if not stat.S_ISREG(st.st_mode):
                    self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "artifact_not_regular_file"})
                    return
                if st.st_size > 32 * 1024 * 1024:
                    self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"ok": False, "error": "artifact_too_large"})
                    return
                with os.fdopen(fd, "rb") as fh:
                    fd = -1
                    head = fh.read(16)
                    if head.startswith(b"\x89PNG\r\n\x1a\n"):
                        sniffed_mime = "image/png"
                        max_bytes = 10 * 1024 * 1024
                    elif len(head) >= 8 and head[4:8] == b"ftyp":
                        sniffed_mime = "video/mp4"
                        max_bytes = 32 * 1024 * 1024
                    else:
                        self._send_json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"ok": False, "error": "unsupported_media_type"})
                        return

                    expected_mime = str(rec.get("artifact_mime") or "").strip().lower()
                    if expected_mime and expected_mime != sniffed_mime:
                        self._send_json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"ok": False, "error": "artifact_mime_mismatch"})
                        return

                    buf = bytearray(head)
                    h = hashlib.sha256(head)
                    while True:
                        chunk = fh.read(65536)
                        if not chunk:
                            break
                        if len(buf) + len(chunk) > max_bytes:
                            self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"ok": False, "error": "artifact_too_large"})
                            return
                        buf.extend(chunk)
                        h.update(chunk)
            finally:
                if fd >= 0:
                    try:
                        os.close(fd)
                    except OSError:
                        pass

            digest_hex = h.hexdigest()
            expected_sha = str(rec.get("artifact_sha256") or "").strip().lower()
            if expected_sha and not hmac.compare_digest(digest_hex, expected_sha):
                self._send_json(
                    HTTPStatus.CONFLICT,
                    {"ok": False, "error": "artifact_digest_mismatch", "message": "Recorded SHA-256 does not match file bytes."},
                )
                return

            fsize = len(buf)
            range_hdr = (self.headers.get("Range") or "").strip()
            if range_hdr.startswith("bytes="):
                spec = range_hdr[6:].split(",")[0].strip()
                p0, _, p1 = spec.partition("-")
                try:
                    if not p0 and p1:
                        suffix = int(p1)
                        start = max(0, fsize - suffix)
                        end = fsize - 1
                    else:
                        start = int(p0) if p0 else 0
                        end = int(p1) if p1 else (fsize - 1)
                except ValueError:
                    self._send_json(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE, {"ok": False, "error": "invalid_range"})
                    return
                if start < 0 or start >= fsize or end < start:
                    self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                    self._send_common_headers()
                    self.send_header("Content-Range", f"bytes */{fsize}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                end = min(fsize - 1, end)
                length = end - start + 1
                self.send_response(HTTPStatus.PARTIAL_CONTENT)
                self._send_common_headers()
                self.send_header("Content-Type", sniffed_mime)
                self.send_header("Content-Security-Policy", "default-src 'none'; sandbox")
                self.send_header("X-Artifact-SHA256", digest_hex)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Range", f"bytes {start}-{end}/{fsize}")
                self.send_header("Content-Length", str(length))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(bytes(buf[start : end + 1]))
                return

            self.send_response(HTTPStatus.OK)
            self._send_common_headers()
            self.send_header("Content-Type", sniffed_mime)
            self.send_header("Content-Security-Policy", "default-src 'none'; sandbox")
            self.send_header("X-Artifact-SHA256", digest_hex)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(fsize))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(bytes(buf))

        def do_HEAD(self) -> None:
            self.do_GET()

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            # Unauthenticated liveness only (zero private data)
            if path == "/api/health":
                self._send_json(
                    HTTPStatus.OK,
                    {"status": "ok", "service": "cavalier-mfd", "locked_gate": True},
                )
                return

            if path == "/api/auth/status":
                authed = self._is_authenticated()
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "authenticated": authed,
                        "unlocked": authed,
                        "pin_length": app.pin_gate.pin_length,
                        "retry_after_secs": 0,
                        "lockout_remaining": 0,
                    },
                )
                return

            if path.startswith("/api/"):
                auto_bridge_get = (
                    path in (
                        "/api/automations/overview",
                        "/api/automations/cases",
                        "/api/automations/compare",
                        "/api/automations/rules",
                        "/api/automations/schedule-preview",
                        "/api/automations/schedule-audit",
                        "/api/automations/runbook-health",
                        "/api/brief/readiness-digest",
                        "/api/fleet/power",
                        "/api/fleet/runway",
                        "/api/power/status",
                        "/api/studio/evidence-sources",
                        "/api/palette/index",
                        "/api/fleet/receipts",
                        "/api/cli-agents/catalog",
                        "/api/cli-agents/runs",
                        "/api/cli-agents/receipts-audit",
                        "/api/projects/mission-preflight",
                        "/api/cli-agents/councils",
                    )
                    or (path.startswith("/api/automations/cases/") and len([p for p in path.split("/") if p]) == 4)
                    or (path.startswith("/api/automations/cases/") and path.endswith("/related") and len([p for p in path.split("/") if p]) == 5)
                    or (path.startswith("/api/automations/cases/") and path.endswith("/brief.md") and len([p for p in path.split("/") if p]) == 5)
                    or (path.startswith("/api/fleet/receipts/") and path.endswith("/artifact") and len([p for p in path.split("/") if p]) == 5)
                    or (path.startswith("/api/cli-agents/runs/") and len([p for p in path.split("/") if p]) == 4)
                    or (path.startswith("/api/cli-agents/councils/") and len([p for p in path.split("/") if p]) == 4)
                    or (path.startswith("/api/cli-agents/councils/") and path.endswith("/brief.md") and len([p for p in path.split("/") if p]) == 5)
                )
                bridge_get_ok = (
                    (path in ("/api/social", "/api/social/media", "/api/social/queue-audit", "/api/social/preflight-diff", "/api/comms", "/api/social/hunts", "/api/focus", "/api/apps/updates") or auto_bridge_get)
                    and self._has_valid_bridge_token()
                )
                if not bridge_get_ok and not self._require_auth():
                    return
                self._guarded(self._handle_api_get, path, qs)
                return

            self._serve_static(path)

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            if path == "/api/auth/unlock":
                try:
                    body = self._read_json_body()
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "bad_request", "message": str(exc)})
                    return
                ok, err = app.pin_gate.verify_pin(str(body.get("pin") or ""), self._client_key())
                if not ok:
                    self._send_json(HTTPStatus.UNAUTHORIZED, {"authenticated": False, "error": "invalid_pin", "message": err})
                    return
                tok = app.pin_gate.create_session_token()
                cookie = f"{COOKIE_NAME}={tok}; HttpOnly; SameSite=Lax; Path=/; Max-Age={SESSION_TTL_SECS}"
                if self._is_https():
                    cookie += "; Secure"
                app.db.log_audit("AUTH_UNLOCK", "MFD", "Operator unlocked MFD gate")
                self._send_json(
                    HTTPStatus.OK,
                    {"authenticated": True, "unlocked": True, "pin_length": app.pin_gate.pin_length},
                    extra_headers=[("Set-Cookie", cookie)],
                )
                return

            if path == "/api/auth/lock":
                cookie = f"{COOKIE_NAME}=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0"
                if self._is_https():
                    cookie += "; Secure"
                app.db.log_audit("AUTH_LOCK", "MFD", "Operator locked MFD gate")
                self._send_json(
                    HTTPStatus.OK,
                    {"authenticated": False, "unlocked": False},
                    extra_headers=[("Set-Cookie", cookie)],
                )
                return

            if not path.startswith("/api/"):
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
                return

            bridge_safe_post = (
                path in ("/api/comms/ingest", "/api/social/ingest", "/api/social/new", "/api/social/thread/reorder",
                "/api/social/bulk-archive", "/api/social/check-duplicate")
                or (path.startswith("/api/social/") and any(path.endswith(sfx) for sfx in ("/save-reply", "/proof", "/delta-draft", "/generate-slide")))
            )
            # v41: /api/hud/direct accepts the loopback bridge token (Cavalier's MCP tools) or a PIN
            # session. /api/hud/clear and GET /api/hud/state stay PIN-session only.
            # v45: the loopback bridge may file hardware prospects as new or watching only.
            bridge_safe_post = bridge_safe_post or path in ("/api/hud/direct", "/api/social/hunts")
            # v46: Cavalier's focus tool may read the board and file or complete a daily goal.
            # Project lane edits and CLI upgrades stay PIN-session only.
            bridge_safe_post = bridge_safe_post or _focus_bridge_post(path)
            # v1.1: Cavalier's automations facade may investigate, pulse, stage, distill, and replay;
            # operator approval (/approve), rule status promotion (/status), and runbook edits stay PIN-only.
            auto_bridge_post = (
                path in ("/api/automations/investigate", "/api/automations/pulse", "/api/automations/rules/distill")
                or (path.startswith("/api/automations/cases/") and path.endswith("/stage") and len([p for p in path.split("/") if p]) == 5)
                or (path.startswith("/api/automations/runbooks/") and path.endswith("/simulate") and len([p for p in path.split("/") if p]) == 5)
                or (path.startswith("/api/automations/rules/") and path.endswith("/replay") and len([p for p in path.split("/") if p]) == 5)
            )
            bridge_safe_post = bridge_safe_post or auto_bridge_post or path == "/api/studio/evidence-snippet"
            operator_only_post = (
                path in (
                    "/api/fleet/power/wake",
                    "/api/fleet/power/wake-for-job",
                    "/api/fleet/power/lease",
                    "/api/fleet/power/unpin",
                    "/api/fleet/power/sleep",
                    "/api/power/wake",
                    "/api/power/wake-for-job",
                    "/api/power/lease",
                    "/api/power/unpin",
                    "/api/power/sleep",
                    "/api/cli-agents/dispatch",
                    "/api/cli-agents/council",
                )
                or (path.startswith("/api/cli-agents/runs/") and path.endswith("/cancel") and len([p for p in path.split("/") if p]) == 5)
                or (path.startswith("/api/cli-agents/councils/") and path.endswith("/cancel") and len([p for p in path.split("/") if p]) == 5)
            )
            if operator_only_post:
                self._via_bridge = False
                if not self._is_authenticated():
                    if self._has_valid_operator_token():
                        pass
                    elif self._has_valid_bridge_token():
                        from ..core.router import drain_request_body
                        if not drain_request_body(self.rfile, self.headers):
                            self.close_connection = True
                        self._body_consumed = True
                        self._send_json(
                            HTTPStatus.FORBIDDEN,
                            {"ok": False, "error": "operator_pin_required", "message": "Operator PIN session required; bridge token rejected."},
                        )
                        return
                    else:
                        if not self._require_auth():
                            return
            else:
                bridge_ok = bool(bridge_safe_post and self._has_valid_bridge_token())
                self._via_bridge = bridge_ok
                if not bridge_ok and not self._require_auth():
                    return

            try:
                body = self._read_json_body()
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "bad_request", "message": str(exc)})
                return

            self._guarded(self._handle_api_post, path, body)

        def _guarded(self, fn: Any, *args: Any) -> None:
            """v47 audit: one bad value or a downstream hiccup returns a calm JSON error, never a
            dropped socket or a traceback in the response."""
            self._responded = False
            try:
                fn(*args)
            except BadArg as exc:
                if not self._responded:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_argument", "message": str(exc)})
                else:
                    self.close_connection = True
            except STREAM_CLIENT_GONE:
                self.close_connection = True
            except Exception as exc:
                sys.stderr.write(f"[cavalier-mfd] handler error on {self.command} {urllib.parse.urlparse(self.path).path}: {type(exc).__name__}\n")
                self.close_connection = True
                if not self._responded:
                    try:
                        self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": "internal_error", "message": "Request failed. Nothing was changed downstream."},
                                        extra_headers=[("Connection", "close")])
                    except STREAM_CLIENT_GONE:
                        pass

        def _sse_write(self, event: str | None, data: Any = None, event_id: int | None = None) -> None:
            parts: list[str] = []
            if event_id is not None:
                parts.append(f"id: {event_id}")
            if event:
                parts.append(f"event: {event}")
            payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str)
            parts.extend("data: " + line for line in payload.splitlines() or [""])
            self.wfile.write(("\n".join(parts) + "\n\n").encode("utf-8"))
            self.wfile.flush()

        def _handle_stream(self) -> None:
            """Read-only SSE: status deltas + timeline advances, closed cleanly before Beacon's 30s timeout."""
            self.close_connection = True
            try:
                last_seen = int((self.headers.get("Last-Event-ID") or "").strip() or "0")
            except ValueError:
                last_seen = 0
            try:
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("X-Accel-Buffering", "no")
                self.send_header("Connection", "keep-alive")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.end_headers()
                # send_header("Connection", "keep-alive") flips this off; each cycle must end with a close.
                self.close_connection = True
                self.wfile.write(f"retry: {STREAM_RETRY_MS}\n: cavalier stream open\n\n".encode("utf-8"))
                self.wfile.flush()

                started = time.monotonic()
                deadline = started + float(app.stream_cycle_secs)
                last_keepalive = started
                last_sig = ""
                audit_cursor = app.db.max_audit_id()
                # v41: every cycle opens with the current HUD Director state, so a directive that
                # landed during the ~2.5s reconnect gap is never lost (clients dedupe by seq).
                hud_snap = app.hud.snapshot()
                hud_seq = hud_snap["seq"]
                if hud_seq:
                    d = hud_snap["directive"]
                    self._sse_write("hud_directive", {"seq": hud_seq, "sync": True, "action": d["action"] if d else "clear", "directive": d})
                if last_seen and audit_cursor > last_seen:
                    self._sse_write("timeline", {"cursor": audit_cursor, "items": app.build_timeline(12)}, event_id=audit_cursor)
                while True:
                    st = app.status_snapshot(force=False)
                    sig = _status_signature(st)
                    if sig != last_sig:
                        last_sig = sig
                        self._sse_write("status", st)
                    else:
                        # Server re-verified the snapshot just now; lets the client keep Sync age honest.
                        subs = st.get("subsystems") or {}
                        ages = {k: v.get("age_secs") for k, v in subs.items() if isinstance(v, dict)}
                        self._sse_write("pulse", {"ts": utc_now(), "ages": ages})
                    cur = app.db.max_audit_id()
                    if cur > audit_cursor:
                        audit_cursor = cur
                        self._sse_write("timeline", {"cursor": cur, "items": app.build_timeline(12)}, event_id=cur)
                    now = time.monotonic()
                    if now - last_keepalive >= float(app.stream_keepalive_secs):
                        last_keepalive = now
                        self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
                    # Sleep until the next status tick, but wake at once for a HUD directive.
                    next_tick = time.monotonic() + float(app.stream_tick_secs)
                    while True:
                        remaining = min(next_tick, deadline) - time.monotonic()
                        if remaining <= 0:
                            break
                        cur_hud = app.hud.wait(hud_seq, remaining)
                        if cur_hud != hud_seq:
                            for frame in app.hud.frames_since(hud_seq):
                                self._sse_write("hud_directive", frame)
                            hud_seq = cur_hud
                    if time.monotonic() >= deadline:
                        break
                self._sse_write("cycle", {"reconnect_ms": STREAM_RETRY_MS}, event_id=audit_cursor)
            except STREAM_CLIENT_GONE:
                return  # client went away mid-cycle; nothing to log
            except Exception as exc:  # never dump a traceback for a read-only stream
                sys.stderr.write(f"[cavalier-mfd] stream cycle ended early: {type(exc).__name__}\n")

        def _handle_nod_mutation(self, method: str) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            if not path.startswith("/api/nod/"):
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
                return
            if not self._require_auth():
                return
            body = None
            if method in ("PATCH", "PUT"):
                try:
                    body = self._read_json_body()
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "bad_request", "message": str(exc)})
                    return
            nod_path = safe_nod_path(path)
            if nod_path is None:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_path"})
                return
            status, data = nod_api(method, nod_path, body=body)
            app.db.log_audit(f"NOD_{method}", nod_path, f"HTTP {status}")
            self._send_json(status, data)

        def do_PATCH(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            if path.startswith("/api/social/hunts/"):
                if not self._require_auth():
                    return
                parts = [seg for seg in path.split("/") if seg]
                if not (len(parts) == 4 and parts[3].isdigit()):
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
                    return
                try:
                    body = self._read_json_body()
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "bad_request", "message": str(exc)})
                    return
                self._apply_hunt_patch(int(parts[3]), body)
                return
            self._handle_nod_mutation("PATCH")

        def do_PUT(self) -> None:
            self._handle_nod_mutation("PUT")

        def do_DELETE(self) -> None:
            self._handle_nod_mutation("DELETE")

        def _handle_api_get(self, path: str, qs: dict[str, list[str]]) -> None:
            if oss_worker_routes.owns(path):
                code, payload = oss_worker_routes.handle("GET", path, None, authenticated=self._is_authenticated())
                self._send_json(code, payload)
                return
            force = (qs.get("refresh", ["0"])[0] == "1")
            if path == "/api/status":
                self._send_json(HTTPStatus.OK, app.status_snapshot(force=force))
                return

            if path == "/api/timeline":
                try:
                    lim = int(qs.get("limit", ["40"])[0])
                except ValueError:
                    lim = 40
                self._send_json(HTTPStatus.OK, {"items": app.build_timeline(lim), "cursor": app.db.max_audit_id()})
                return

            if path == "/api/stream":
                self._handle_stream()
                return

            if path == "/api/hud/state":
                self._send_json(HTTPStatus.OK, app.hud.snapshot())
                return

            if path == "/api/apps/github":
                self._send_json(HTTPStatus.OK, apps_deck.get_github_repos(refresh=force))
                return

            if path == "/api/apps/updates":
                self._send_json(HTTPStatus.OK, updates_hub.scan_updates(force=force))
                return

            if path == "/api/focus":
                self._send_json(HTTPStatus.OK, focus_hub.build_snapshot(app.db))
                return

            if path in ("/api/projects/board", "/api/projects/progress"):
                self._send_json(HTTPStatus.OK, focus_hub.build_projects_board(app.db))
                return

            if path == "/api/arena/summary":
                self._send_json(HTTPStatus.OK, get_arena_summary())
                return

            # ---- v47 + R6-B: Unified Morning Command Brief + Laya gate status (PIN session only) ----
            if path == "/api/brief/morning":
                self._send_json(
                    HTTPStatus.OK,
                    morning_brief.build_brief(app.db, slow_jobs=app.brief_slow_jobs, power_hub=app.power_hub),
                )
                return

            if path == "/api/brief/readiness-digest":
                q_hours = (qs.get("hours") or ["24"])[0].strip()
                q_tol = (qs.get("tolerance_mins") or ["5"])[0].strip()
                q_lim = (qs.get("receipts_limit") or ["50"])[0].strip()
                q_at = (qs.get("at") or [""])[0].strip() or None
                q_tz = (qs.get("tz") or [""])[0].strip() or None
                st_rd, res_rd = app.readiness_digest.build(
                    hours=q_hours,
                    tolerance_mins=q_tol,
                    receipts_limit=q_lim,
                    at=q_at,
                    tz=q_tz,
                )
                self._send_json(st_rd, res_rd)
                return

            if path == "/api/laya/status":
                self._send_json(HTTPStatus.OK, {"ok": True, "laya": laya_gate.status(probe=True)})
                return

            # ---- v43 REQ-33: Multi-Platform Social Hub (PIN-session gated like every /api GET) ----
            if path == "/api/social/hunts":
                self._send_json(HTTPStatus.OK, self._hunts_snapshot())
                return

            if path == "/api/social/playbook":
                from ..core.config import load_persona, public_persona_view
                pb_data = dict(playbook_hub.get_playbook(refresh=force))
                rt = app.db.get_repeat_targets()
                pb_data["repeat_targets"] = rt
                pb_data["repeat_target_handles"] = [h.lstrip("@").lower() for h in rt]
                pb_data["persona"] = public_persona_view(load_persona())
                self._send_json(HTTPStatus.OK, pb_data)
                return

            if path == "/api/social/metrics":
                try:
                    lim = int((qs.get("limit") or ["30"])[0] or 30)
                except ValueError:
                    lim = 30
                self._send_json(HTTPStatus.OK, app.metrics.summary(limit=lim))
                return

            if path == "/api/social/metrics/export":
                try:
                    lim = int((qs.get("limit") or ["90"])[0] or 90)
                except ValueError:
                    lim = 90
                md = app.metrics.export_markdown(limit=lim).encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self._send_common_headers()
                self.send_header("Content-Type", "text/markdown; charset=utf-8")
                self.send_header("Content-Disposition", 'attachment; filename="metrics-log.md"')
                self.send_header("Content-Length", str(len(md)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(md)
                return

            if path == "/api/social/status":
                x_info = probe_x_bridge()
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "x_bridge": x_info,
                        "window_override": x_info.get("window_override") or get_window_override(),
                        "nl": x_info.get("nl") or is_nl_awake(),
                        "shaker_armed": app.db.get_state("social_shaker_armed", "1") == "1",
                        "counts": app.db.count_social_badges(),
                    },
                )
                return

            if path == "/api/social/github/repos":
                self._send_json(HTTPStatus.OK, apps_deck.get_github_repos(refresh=force))
                return

            if path in ("/api/social/github/repo", "/api/social/github/issues", "/api/social/github/audit"):
                repo = (qs.get("name") or qs.get("repo") or [""])[0].strip()
                if not social_platforms.valid_repo(repo):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_repo", "message": "Repository name is not valid."})
                    return
                if path.endswith("/repo"):
                    res = social_platforms.get_repo_overview(repo, refresh=force)
                elif path.endswith("/issues"):
                    state_q = (qs.get("state") or ["open"])[0].strip().lower()
                    if state_q not in ("open", "closed", "all"):
                        self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_state"})
                        return
                    kind_q = (qs.get("kind") or ["issue"])[0].strip().lower()
                    res = social_platforms.list_issues(repo, state=state_q, kind=kind_q, refresh=force)
                else:
                    res = social_platforms.audit_repo(repo)
                self._send_json(HTTPStatus.OK, res)
                return

            if path == "/api/social/hf":
                self._send_json(HTTPStatus.OK, social_platforms.get_hf_hub(refresh=force))
                return

            if path == "/api/social/hf/audit":
                code_a, res_a = social_platforms.audit_hf_export((qs.get("target") or [""])[0])
                self._send_json(code_a, res_a)
                return

            if path == "/api/apps/n8n":
                self._send_json(HTTPStatus.OK, apps_deck.list_n8n_workflows())
                return

            if path == "/api/comms":
                st_filter = qs.get("status", ["ALL"])[0]
                items = [app.enrich_comms_item(i) for i in app.db.list_comms(st_filter)]
                counts = {"PENDING": 0, "STAGED": 0, "HELD": 0, "DISMISSED": 0, "ALL": 0}
                for raw in app.db.list_comms("ALL"):
                    counts["ALL"] += 1
                    if raw["status"] in counts:
                        counts[raw["status"]] += 1
                self._send_json(HTTPStatus.OK, {"items": items, "counts": counts})
                return

            if path == "/api/dispatch":
                self._send_json(HTTPStatus.OK, {"items": app.db.list_dispatches()})
                return

            if path == "/api/automations/overview":
                self._send_json(HTTPStatus.OK, app.automations.overview())
                return

            if path == "/api/automations/schedule-preview":
                q_hours = (qs.get("hours") or ["24"])[0].strip()
                q_step = (qs.get("step_mins") or ["30"])[0].strip()
                q_count = (qs.get("count") or ["6"])[0].strip()
                raw_qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query, keep_blank_values=True)
                q_rb_id = (raw_qs.get("runbook_id") or [""])[0] if "runbook_id" in raw_qs else None
                q_at = (qs.get("at") or [""])[0].strip() or None
                q_tz = (qs.get("tz") or [""])[0].strip() or None
                st_sp, res_sp = app.schedule_previewer.preview(
                    hours=q_hours,
                    step_mins=q_step,
                    count=q_count,
                    runbook_id=q_rb_id,
                    at=q_at,
                    tz=q_tz,
                )
                self._send_json(st_sp, res_sp)
                return

            if path == "/api/automations/schedule-audit":
                q_hours = (qs.get("hours") or ["24"])[0].strip()
                q_tol = (qs.get("tolerance_mins") or ["5"])[0].strip()
                raw_qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query, keep_blank_values=True)
                q_rb_id = (raw_qs.get("runbook_id") or [""])[0] if "runbook_id" in raw_qs else None
                q_at = (qs.get("at") or [""])[0].strip() or None
                q_tz = (qs.get("tz") or [""])[0].strip() or None
                st_sa, res_sa = app.schedule_auditor.audit(
                    hours=q_hours,
                    runbook_id=q_rb_id,
                    tolerance_mins=q_tol,
                    at=q_at,
                    tz=q_tz,
                )
                self._send_json(st_sa, res_sa)
                return

            if path == "/api/automations/runbook-health":
                q_hours = (qs.get("hours") or ["24"])[0].strip()
                raw_qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query, keep_blank_values=True)
                q_rb_id = (raw_qs.get("runbook_id") or [""])[0] if "runbook_id" in raw_qs else None
                q_at = (qs.get("at") or [""])[0].strip() or None
                q_tz = (qs.get("tz") or [""])[0].strip() or None
                st_rh, res_rh = app.runbook_health.evaluate(
                    hours=q_hours,
                    runbook_id=q_rb_id,
                    at=q_at,
                    tz=q_tz,
                )
                self._send_json(st_rh, res_rh)
                return

            if path == "/api/automations/compare":
                left_q = (qs.get("left") or [""])[0].strip()
                right_q = (qs.get("right") or [""])[0].strip()
                st_cmp, res_cmp = app.evidence_composer.compare_records(left_q, right_q)
                self._send_json(st_cmp, res_cmp)
                return

            if path == "/api/automations/cases":
                st_q = (qs.get("status") or [""])[0].strip()
                tk_q = (qs.get("target_kind") or [""])[0].strip()
                lim_q = arg_int((qs.get("limit") or ["50"])[0], 50, 1, 200, "limit")
                self._send_json(HTTPStatus.OK, {"ok": True, "cases": app.db.list_cases(status=st_q, target_kind=tk_q, limit=lim_q)})
                return

            if path.startswith("/api/automations/cases/"):
                parts = [seg for seg in path.split("/") if seg]
                if len(parts) == 4:
                    case_obj = app.db.get_case(parts[3])
                    if not case_obj:
                        self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "case_not_found"})
                        return
                    self._send_json(HTTPStatus.OK, {"ok": True, "case": case_obj})
                    return
                if len(parts) == 5 and parts[4] == "related":
                    lim_q = arg_int((qs.get("limit") or ["5"])[0], 5, 1, 20, "limit")
                    st_rel, res_rel = app.evidence_composer.find_related_cases(parts[3], limit=lim_q)
                    self._send_json(st_rel, res_rel)
                    return
                if len(parts) == 5 and parts[4] == "brief.md":
                    fmt_q = (qs.get("format") or ["md"])[0].strip().lower()
                    self._serve_evidence_brief(parts[3], want_sha256=(fmt_q == "sha256"))
                    return

            if path == "/api/automations/rules":
                st_q = (qs.get("status") or [""])[0].strip()
                self._send_json(HTTPStatus.OK, {"ok": True, "rules": app.db.list_rules(status=st_q)})
                return

            if path in ("/api/fleet/power", "/api/power/status"):
                self._send_json(HTTPStatus.OK, app.power_hub.get_power_status())
                return

            if path == "/api/fleet/runway":
                q_mb = (qs.get("required_vram_mb") or [""])[0].strip() or None
                q_gb = (qs.get("required_vram_gb") or [""])[0].strip() or None
                st_rw, res_rw = app.fleet_runway.evaluate(
                    required_vram_mb=q_mb,
                    required_vram_gb=q_gb,
                )
                self._send_json(st_rw, res_rw)
                return

            if path == "/api/studio/evidence-sources":
                lim_q = arg_int((qs.get("limit") or ["20"])[0], 20, 1, 50, "limit")
                self._send_json(HTTPStatus.OK, app.evidence_composer.list_sources(limit=lim_q))
                return

            if path == "/api/palette/index":
                lim_q = arg_int((qs.get("limit") or ["60"])[0], 60, 1, 60, "limit")
                self._send_json(
                    HTTPStatus.OK,
                    build_palette_index(app.db, power_hub=app.power_hub, max_items=lim_q),
                )
                return

            if path == "/api/fleet/receipts":
                lim_q = arg_int((qs.get("limit") or ["40"])[0], 40, 1, 200, "limit")
                self._send_json(HTTPStatus.OK, app.cli_agents.list_fleet_receipts(limit=lim_q))
                return

            if path.startswith("/api/fleet/receipts/"):
                parts = [seg for seg in path.split("/") if seg]
                if len(parts) == 5 and parts[4] == "artifact":
                    self._serve_receipt_artifact(parts[3])
                    return

            if path == "/api/projects/mission-preflight":
                raw_qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query, keep_blank_values=True)
                q_ws = (raw_qs.get("workspace") or [""])[0] if "workspace" in raw_qs else None
                q_lane = (raw_qs.get("lane") or [""])[0] if "lane" in raw_qs else None
                st_mp, res_mp = app.mission_preflight.check(workspace=q_ws, lane=q_lane)
                self._send_json(st_mp, res_mp)
                return

            if path == "/api/cli-agents/catalog":
                self._send_json(HTTPStatus.OK, app.cli_agents.catalog())
                return

            if path == "/api/cli-agents/runs":
                lim_q = arg_int((qs.get("limit") or ["40"])[0], 40, 1, 200, "limit")
                self._send_json(HTTPStatus.OK, app.cli_agents.list_runs(limit=lim_q))
                return

            if path == "/api/cli-agents/receipts-audit":
                raw_qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query, keep_blank_values=True)
                q_lim = (raw_qs.get("limit") or [""])[0] if "limit" in raw_qs else None
                st_ra, res_ra = app.receipts_auditor.audit(limit=q_lim)
                self._send_json(st_ra, res_ra)
                return

            if path.startswith("/api/cli-agents/runs/"):
                parts = [seg for seg in path.split("/") if seg]
                if len(parts) == 4:
                    st_r, res_r = app.cli_agents.get_run(parts[3])
                    self._send_json(st_r, res_r)
                    return

            if path == "/api/cli-agents/councils":
                lim_q = arg_int((qs.get("limit") or ["25"])[0], 25, 1, 100, "limit")
                self._send_json(HTTPStatus.OK, app.cli_agents.list_councils(limit=lim_q))
                return

            if path.startswith("/api/cli-agents/councils/"):
                parts = [seg for seg in path.split("/") if seg]
                if len(parts) == 4:
                    st_c, res_c = app.cli_agents.get_council(parts[3])
                    self._send_json(st_c, res_c)
                    return
                if len(parts) == 5 and parts[4] == "brief.md":
                    fmt_q = (qs.get("format") or ["md"])[0].strip().lower()
                    self._serve_evidence_brief(parts[3], want_sha256=(fmt_q == "sha256"))
                    return

            if path == "/api/chat/live":
                try:
                    since_ms = max(0.0, float(qs.get("since_ms", ["0"])[0] or "0"))
                except ValueError:
                    raise BadArg("since_ms must be a number") from None
                if since_ms != since_ms or since_ms == float("inf"):
                    since_ms = 0.0
                job_id = (qs.get("job_id", [""])[0] or "").strip()
                payload = get_nod_live_chat_state(since_ms=since_ms)
                if job_id:
                    with app.chat_jobs_lock:
                        job = app.chat_jobs.get(job_id)
                        if job:
                            payload["job_id"] = job_id
                            payload["job_status"] = job.get("status", "running")
                            if job.get("status") == "done" and job.get("reply"):
                                payload["reply"] = job["reply"]
                                payload["degraded_fallback"] = bool(job.get("degraded_fallback"))
                                payload["fallback_notice"] = str(job.get("fallback_notice") or "")
                            elif job.get("status") == "error":
                                payload["error"] = job.get("error") or "Chat turn failed"
                        else:
                            payload["job_id"] = job_id
                            payload["job_status"] = "unknown"
                self._send_json(HTTPStatus.OK, payload)
                return

            if path == "/api/chat":
                halted, _, _ = app.db.is_halted()
                cart = app.db.get_state("active_cartridge", "diffuser/qwen3-8b")
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "messages": app.db.list_chat_messages(80),
                        "active_cartridge": cart,
                        "halted": halted,
                    },
                )
                return

            if path == "/api/memory/graph":
                as_of = (qs.get("as_of", [""])[0] or "").strip()[:40] or None
                self._send_json(HTTPStatus.OK, get_thaladex_memory_graph(as_of))
                return

            if path == "/api/memory":
                q = (qs.get("q", [""])[0] or "").strip()
                snap = get_thaladex_cavalier_snapshot()
                search_res = search_thaladex(q, layer="cavalier", limit=12) if q else None
                self._send_json(HTTPStatus.OK, {"snapshot": snap, "search": search_res})
                return

            if path == "/api/fleet/vitals":
                # v27 REQ-16: read-only NUC vitals + spend/CU guardrails (cached slow sources).
                self._send_json(
                    HTTPStatus.OK,
                    fleet_vitals.get_fleet_vitals(
                        lambda: _nod_bridge.get_nod_workspace_bundle(),
                        lambda: _integrations.probe_diffuser(),
                    ),
                )
                return

            if path == "/api/fleet/jobs":
                try:
                    lim = int((qs.get("limit") or ["25"])[0])
                except ValueError:
                    lim = 25
                self._send_json(HTTPStatus.OK, get_diffuser_jobs(max(1, min(50, lim))))
                return

            if path == "/api/system":
                halted, halt_reason, halt_updated = app.db.is_halted()
                pending = app.db.count_pending_comms()
                cart = app.db.get_state("active_cartridge", "diffuser/qwen3-8b")
                status_data = compute_mfd_status(halted, halt_reason, pending, cart, force=force)
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "status": status_data,
                        "halt": {"halted": halted, "reason": halt_reason, "updated_at": halt_updated},
                        "cartridges": CARTRIDGE_CATALOG,
                        "active_cartridge": cart,
                        "audit_log": app.db.list_recent_audit(20),
                        "extras": probe_laya_and_n8n(),
                        "x_bridge": probe_x_bridge(),
                        "nod_models": nod_api("GET", "/api/models", timeout=5.0)[1],
                    },
                )
                return

            if path == "/api/social/media":
                files: list[dict[str, Any]] = []
                seen_names: set[str] = set()
                for mdir in _configured_media_dirs(app.media_dir):
                    if not mdir.is_dir():
                        continue
                    for fp in sorted(mdir.iterdir(), key=lambda x: x.name.lower()):
                        if fp.name in seen_names or fp.is_symlink():
                            continue
                        if fp.is_file() and fp.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".mp4", ".mov", ".webm"):
                            seen_names.add(fp.name)
                            files.append({
                                "name": fp.name,
                                "path": str(fp),
                                "url": f"/api/social/media/{urllib.parse.quote(fp.name)}",
                                "size": fp.stat().st_size,
                            })
                self._send_json(HTTPStatus.OK, {"files": files})
                return

            if path.startswith("/api/social/media/"):
                fname = urllib.parse.unquote(path[len("/api/social/media/"):]).strip()
                if not fname or "/" in fname or chr(92) in fname or ".." in fname:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid_filename"})
                    return
                target = _find_media_file(fname, app.media_dir)
                if target is None:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
                    return
                mime, _ = mimetypes.guess_type(str(target))
                ctype = mime or "application/octet-stream"
                safe_inline = (ctype.startswith("image/") and ctype != "image/svg+xml") or ctype.startswith("video/")
                fsize = target.stat().st_size
                range_hdr = (self.headers.get("Range") or "").strip()
                if range_hdr.startswith("bytes="):
                    spec = range_hdr[6:].split(",")[0].strip()
                    p0, _, p1 = spec.partition("-")
                    try:
                        start = int(p0) if p0 else 0
                        end = int(p1) if p1 else (fsize - 1)
                        start = max(0, start)
                        end = min(fsize - 1, end)
                    except ValueError:
                        start, end = 0, fsize - 1
                    if start > end or start >= fsize:
                        self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                        self._send_common_headers()
                        self.send_header("Content-Range", f"bytes */{fsize}")
                        self.end_headers()
                        return
                    length = end - start + 1
                    self.send_response(HTTPStatus.PARTIAL_CONTENT)
                    self._send_common_headers()
                    self.send_header("Content-Type", ctype)
                    if not safe_inline:
                        self.send_header("Content-Disposition", "attachment")
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Range", f"bytes {start}-{end}/{fsize}")
                    self.send_header("Content-Length", str(length))
                    self.end_headers()
                    with target.open("rb") as fh:
                        fh.seek(start)
                        rem = length
                        while rem > 0:
                            chunk = fh.read(min(65536, rem))
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            rem -= len(chunk)
                    return
                self.send_response(HTTPStatus.OK)
                self._send_common_headers()
                self.send_header("Content-Type", ctype)
                if not safe_inline:
                    self.send_header("Content-Disposition", "attachment")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(fsize))
                self.end_headers()
                with target.open("rb") as fh:
                    while True:
                        chunk = fh.read(65536)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                return

            if path == "/api/social/preflight-diff":
                raw_qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query, keep_blank_values=True)
                q_draft_id = (raw_qs.get("draft_id") or [""])[0] if "draft_id" in raw_qs else None
                q_draft_a = (raw_qs.get("draft_a") or [""])[0] if "draft_a" in raw_qs else None
                q_draft_b = (raw_qs.get("draft_b") or [""])[0] if "draft_b" in raw_qs else None
                st_pd, res_pd = app.preflight_differ.diff(
                    draft_id=q_draft_id,
                    draft_a=q_draft_a,
                    draft_b=q_draft_b,
                )
                self._send_json(st_pd, res_pd)
                return

            if path == "/api/social/queue-audit":
                q_bucket = (qs.get("bucket") or ["all"])[0].strip().lower() or "all"
                q_limit = arg_int((qs.get("limit") or ["80"])[0], 80, 1, 160, "limit")
                raw_qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query, keep_blank_values=True)
                q_draft_id = (raw_qs.get("draft_id") or [""])[0] if "draft_id" in raw_qs else None
                st_qa, res_qa = app.queue_auditor.audit_queue(
                    bucket=q_bucket,
                    limit=q_limit,
                    draft_id=q_draft_id,
                )
                self._send_json(st_qa, res_qa)
                return

            if path == "/api/social":
                bucket = qs.get("bucket", [""])[0] or None
                x_info = probe_x_bridge()
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "items": app.db.list_social_items(bucket),
                        "counts": app.db.count_social_badges(),
                        "x_bridge": x_info,
                        "window_override": x_info.get("window_override") or {"active": False, "override_until_utc": None, "remaining_seconds": 0, "remaining_secs": 0},
                        "nl": x_info.get("nl") or is_nl_awake(),
                        "shaker_armed": app.db.get_state("social_shaker_armed", "1") == "1",
                        "auto_fetch": app.db.get_state("social_auto_fetch", "0") == "1",
                        "auto_discover_next_utc": app.db.get_state("social_auto_discover_next_utc", ""),
                        "auto_discover_last_utc": app.db.get_state("social_auto_discover_last_utc", ""),
                        "niches": app.db.get_social_niches(),
                    },
                )
                return

            if path == "/api/nod/models":
                st_m, data_m = nod_api("GET", "/api/models", timeout=6.0)
                self._send_json(st_m, data_m)
                return

            if path == "/api/nod/workspace":
                self._send_json(HTTPStatus.OK, get_nod_workspace_bundle())
                return

            if path == "/api/nod/runs":
                st_s, scheds = nod_api("GET", "/api/schedules", timeout=6.0)
                st_r, runs = nod_api("GET", "/api/schedule-runs", timeout=6.0)
                st_t, tasks = nod_api("GET", "/api/tasks", timeout=6.0)
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "schedules": scheds if st_s == 200 and isinstance(scheds, list) else [],
                        "runs": (runs.get("runs") if st_r == 200 and isinstance(runs, dict) else []),
                        "tasks": tasks if st_t == 200 and isinstance(tasks, list) else [],
                    },
                )
                return

            if path == "/api/nod/memory":
                st_m, mem = nod_api("GET", "/api/memory", timeout=6.0)
                self._send_json(st_m, mem)
                return

            if path == "/api/nod/approvals":
                st_a, data_a = list_nod_approvals()
                self._send_json(st_a, data_a)
                return

            if path.startswith("/api/nod/"):
                nod_path = safe_nod_path(path)
                if nod_path is None:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_path"})
                    return
                st_n, data_n = nod_api("GET", nod_path, timeout=8.0)
                self._send_json(st_n, data_n)
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})

        def _halt_blocked(self, audit_action: str, target: str | None, message: str) -> bool:
            """Send 423 Locked and audit when HALT is engaged. Returns True when blocked."""
            halted, reason, _ = app.db.is_halted()
            if not halted:
                return False
            app.db.log_audit(audit_action, (target or None) and str(target)[:60], "blocked: halt_active")
            self._send_json(HTTPStatus.LOCKED, {"ok": False, "error": "halt_active", "message": reason or message})
            return True

        def _handle_update_run(self, body: dict[str, Any]) -> None:
            target = str((body or {}).get("target") or "").strip()
            halted, reason, _ = app.db.is_halted()
            if halted:
                app.db.log_audit("UPDATE_RUN_BLOCKED", target[:40] or None, "blocked: halt_active")
                self._send_json(
                    HTTPStatus.LOCKED,
                    {
                        "ok": False,
                        "error": "halt_active",
                        "message": reason or "HALT is active. Release HALT before running a CLI update.",
                    },
                )
                return
            result = updates_hub.run_safe_update(target)
            status = int(result.get("status") or (200 if result.get("ok") else 502))
            if status == 400:
                app.db.log_audit("UPDATE_RUN_REJECTED", None, "rejected: not on the safe CLI whitelist")
            elif result.get("ok"):
                app.db.log_audit("UPDATE_RUN", target, "safe CLI update finished")
            else:
                app.db.log_audit("UPDATE_RUN", target, f"safe CLI update status {status}")
            self._send_json(status, result)

        def _handle_focus_write(self, path: str, body: dict[str, Any]) -> None:
            if self._halt_blocked("FOCUS_WRITE_BLOCKED", path, "HALT is active. Release HALT before modifying focus goals or projects."):
                return
            if path == "/api/focus/goals":
                status, payload = focus_hub.create_goal(app.db, body)
                self._send_json(status, payload)
                return
            parts = [seg for seg in path.split("/") if seg]
            if len(parts) == 5 and parts[:3] == ["api", "focus", "goals"] and parts[3].isdigit() and parts[4] == "update":
                status, payload = focus_hub.update_goal(app.db, int(parts[3]), body)
                self._send_json(status, payload)
                return
            if len(parts) == 4 and parts[:3] == ["api", "focus", "projects"]:
                status, payload = focus_hub.update_project(app.db, parts[3], body)
                self._send_json(status, payload)
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})

        def _handle_n8n_trigger(self, body: dict[str, Any]) -> None:
            wid = str(body.get("workflow_id") or "").strip()
            if not apps_deck.valid_workflow_id(wid):
                app.db.log_audit("N8N_WORKFLOW_TRIGGER", None, "rejected: invalid workflow_id")
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_workflow_id"})
                return
            halted, reason, _ = app.db.is_halted()
            if halted:
                app.db.log_audit("N8N_WORKFLOW_TRIGGER", wid, "blocked: halt_active")
                self._send_json(
                    HTTPStatus.LOCKED,
                    {"ok": False, "error": "halt_active", "message": reason or "HALT kill-switch is active; release HALT before triggering workflows."},
                )
                return
            meta_status, wf = apps_deck.get_n8n_workflow(wid)
            if meta_status != "ok" or not wf:
                code = HTTPStatus.NOT_FOUND if meta_status == "not_found" else HTTPStatus.SERVICE_UNAVAILABLE
                app.db.log_audit("N8N_WORKFLOW_TRIGGER", wid, f"blocked: workflow_{meta_status}")
                self._send_json(
                    code,
                    {"ok": False, "error": f"workflow_{meta_status}", "message": "Workflow metadata unavailable from n8n; trigger refused."},
                )
                return
            if not apps_deck.is_cavalier_safe(wf):
                app.db.log_audit("N8N_WORKFLOW_TRIGGER", wid, "blocked: not_cavalier_safe")
                self._send_json(
                    HTTPStatus.FORBIDDEN,
                    {"ok": False, "error": "not_cavalier_safe", "message": "Add tag 'cavalier-safe' in n8n to enable one-click trigger."},
                )
                return
            code, res = apps_deck.trigger_n8n_workflow(wf)
            name = str(wf.get("name") or wid)[:80]
            outcome = "triggered" if res.get("ok") else f"failed: {res.get('error')}"
            app.db.log_audit("N8N_WORKFLOW_TRIGGER", wid, f"{outcome} ({name})")
            res["workflow_id"] = wid
            self._send_json(code, res)

        def _hunts_snapshot(self) -> dict[str, Any]:
            rows = app.db.list_opportunities()
            return {
                "opportunities": rows,
                "counts": hunts_hub.opportunity_counts(rows),
                "lemonade_spec": hunts_hub.lemonade_spec(),
                "schedule": hunts_hub.get_hunt_schedule(),
            }

        def _apply_hunt_patch(self, opp_id: int, body: dict[str, Any]) -> None:
            try:
                row = app.db.update_opportunity(opp_id, body)
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_hunt", "message": str(exc)})
                return
            if row is None:
                self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "not_found", "message": "Prospect not found."})
                return
            app.db.log_audit("HUNT_UPDATE", str(row["id"]), f"{row['slug']} status={row['status']}")
            self._send_json(HTTPStatus.OK, {"ok": True, "opportunity": row})

        def _handle_hunts_write(self, path: str, body: dict[str, Any]) -> None:
            if path == "/api/social/hunts":
                via = bool(getattr(self, "_via_bridge", False))
                try:
                    row = app.db.upsert_opportunity(body, from_bridge=via)
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_hunt", "message": str(exc)})
                    return
                app.db.log_audit("HUNT_UPSERT", row["slug"], f"status={row['status']} bridge={1 if via else 0}")
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True, "opportunity": row, "counts": hunts_hub.opportunity_counts(app.db.list_opportunities())},
                )
                return
            if path == "/api/social/hunts/schedule":
                enabled = body.get("enabled")
                if not isinstance(enabled, bool):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_hunt", "message": "enabled must be true or false"})
                    return
                if enabled and self._halt_blocked("HUNT_SCHEDULE_BLOCKED", "enabled", "HALT is active. Release HALT before enabling the morning hunt."):
                    return
                cron = str(body.get("cron") or hunts_hub.DEFAULT_CRON) if "cron" in body else hunts_hub.DEFAULT_CRON
                result = hunts_hub.ensure_or_toggle_hunt_schedule(enabled=enabled, cron=cron)
                app.db.log_audit("HUNT_SCHEDULE", "enabled" if enabled else "paused", "ok" if result.get("ok") else str(result.get("error") or "failed"))
                if result.get("error") in ("invalid_enabled", "invalid_cron"):
                    code = HTTPStatus.BAD_REQUEST
                elif result.get("ok"):
                    code = HTTPStatus.OK
                else:
                    code = HTTPStatus.BAD_GATEWAY
                self._send_json(code, result)
                return
            if path == "/api/social/hunts/run-now":
                halted, reason, _ = app.db.is_halted()
                if halted:
                    app.db.log_audit("HUNT_RUN_BLOCKED", None, "blocked: halt_active")
                    self._send_json(
                        HTTPStatus.LOCKED,
                        {"ok": False, "error": "halt_active", "message": reason or "HALT is active. Release HALT before running the hunt."},
                    )
                    return
                result = hunts_hub.run_hunt_schedule_now()
                app.db.log_audit("HUNT_RUN", str(result.get("schedule_id") or ""), "started" if result.get("ok") else str(result.get("error") or "failed"))
                self._send_json(HTTPStatus.OK if result.get("ok") else HTTPStatus.BAD_GATEWAY, result)
                return
            if path.startswith("/api/social/hunts/") and path.endswith("/update"):
                parts = [seg for seg in path.split("/") if seg]
                if len(parts) == 5 and parts[3].isdigit():
                    self._apply_hunt_patch(int(parts[3]), body)
                    return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})

        def _handle_api_post(self, path: str, body: dict[str, Any]) -> None:
            if oss_worker_routes.owns(path):
                code, payload = oss_worker_routes.handle(
                    "POST", path, body, authenticated=self._is_authenticated(),
                    content_type=self.headers.get("Content-Type"),
                )
                audit = payload.pop("audit", None) if isinstance(payload, dict) else None
                if audit and code == 200:
                    app.db.log_audit(audit["action"], audit["target"], audit["detail"])
                self._send_json(code, payload)
                return
            if path == "/api/apps/updates/run":
                self._handle_update_run(body)
                return

            if path == "/api/arena/run":
                if self._halt_blocked("ARENA_RUN_BLOCKED", str(body.get("suite_id") or "")[:40], "HALT is active. Release HALT before starting an Arena run."):
                    return
                code_a, res_a = trigger_arena_run(body)
                app.db.log_audit(
                    "ARENA_RUN_TRIGGER",
                    str(body.get("suite_id") or "")[:40],
                    f"family={str(body.get('family') or '')[:32]} status={code_a} ok={bool(res_a.get('ok'))}",
                )
                self._send_json(code_a, res_a)
                return

            if path == "/api/focus/goals" or path.startswith("/api/focus/"):
                self._handle_focus_write(path, body)
                return

            if path == "/api/social/hunts" or path.startswith("/api/social/hunts/"):
                self._handle_hunts_write(path, body)
                return

            if path == "/api/social/github/triage":
                clean_t, err_t = social_platforms.validate_triage(body)
                if clean_t is None:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": err_t})
                    return
                pf_t = run_preflight(clean_t["draft_text"], "github", None, "github_reply")
                res_t = social_platforms.stage_triage(clean_t, app.db.ingest_comms)
                if res_t.get("ok"):
                    app.db.log_audit("GITHUB_TRIAGE_STAGED", res_t.get("comms_id") or clean_t["repo"],
                                     f"{clean_t['repo']} #{clean_t['number']} staged in Comms ({res_t.get('via')})")
                    self._send_json(HTTPStatus.OK, dict(res_t, preflight=pf_t))
                else:
                    self._send_json(HTTPStatus.BAD_GATEWAY, dict(res_t, message="Could not stage the reply. Nothing was posted."))
                return

            if path == "/api/hud/direct":
                source = "cavalier" if getattr(self, "_via_bridge", False) else "operator"
                try:
                    clean = validate_hud_directive(body, app.media_dir)
                except HudError as exc:
                    self._send_json(exc.status, {"ok": False, "error": exc.code, "message": str(exc)})
                    return
                frame = app.hud.direct(clean, source)
                d = frame["directive"]
                app.db.log_audit("HUD_DIRECT" if d["action"] != "clear" else "HUD_CLEAR", d["id"],
                                 hud_clean(f"{d['action']}: {d.get('reason') or d.get('title') or d.get('surface') or d.get('node_id') or d.get('filename') or ''}", 160))
                self._send_json(HTTPStatus.OK, {"ok": True, "seq": frame["seq"], "directive": d})
                return

            if path == "/api/brief/morning/project":
                brief = morning_brief.build_brief(app.db, slow_jobs=app.brief_slow_jobs, power_hub=app.power_hub)
                try:
                    clean_b = validate_hud_directive(brief["card"], app.media_dir)
                except HudError as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": exc.code, "message": str(exc)})
                    return
                frame_b = app.hud.direct(clean_b, "operator")
                d_b = frame_b["directive"]
                app.db.log_audit("BRIEF_PROJECT", d_b["id"], f"metrics={len(d_b.get('metrics') or [])} items={len(d_b.get('items') or [])}")
                brief["card"] = d_b
                self._send_json(HTTPStatus.OK, {"ok": True, "seq": frame_b["seq"], "action": d_b["action"], "directive": d_b, "brief": brief})
                return

            if path == "/api/hud/clear":
                frame = app.hud.clear("operator", hud_clean(body.get("reason"), 140))
                app.db.log_audit("HUD_CLEAR", frame["directive"]["id"], "Operator returned the HUD")
                self._send_json(HTTPStatus.OK, {"ok": True, "seq": frame["seq"], "active": False})
                return

            if path == "/api/apps/n8n/trigger":
                self._handle_n8n_trigger(body)
                return

            if path == "/api/halt":
                halted = bool(body.get("halted"))
                reason = str(body.get("reason") or "")
                res = app.db.set_halted(halted, reason)
                self._send_json(HTTPStatus.OK, res)
                return

            if path == "/api/preflight":
                pf = run_preflight(
                    text=str(body.get("text") or ""),
                    platform=str(body.get("platform") or "x"),
                    attachments=body.get("attachments"),
                    context_type=str(body.get("context_type") or "general"),
                    item_kind=str(body.get("format_kind") or body.get("item_kind") or "post"),
                    author_handle=str(body.get("author_handle") or body.get("target_handle") or ""),
                    cover_path=str(body.get("cover_path") or ""),
                )
                if body.get("target_handle") or body.get("linked_post_url") or body.get("playbook") or body.get("is_original") or body.get("mode") == "original":
                    pb_ctx = dict(playbook_hub.get_playbook())
                    rt = app.db.get_repeat_targets()
                    pb_ctx["repeat_targets"] = rt
                    pb_ctx["repeat_target_handles"] = [h.lstrip("@").lower() for h in rt]
                    pf["playbook"] = check_reply_playbook(
                        str(body.get("text") or ""),
                        target_handle=str(body.get("target_handle") or ""),
                        linked_post_url=str(body.get("linked_post_url") or ""),
                        playbook=pb_ctx,
                        is_original=bool(body.get("is_original") or body.get("mode") == "original"),
                        target_url=str(body.get("target_url") or ""),
                    )
                self._send_json(HTTPStatus.OK, pf)
                return

            if path == "/api/comms/ingest":
                if not str(body.get("source_body") or "").strip():
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "missing_source_body"})
                    return
                payload_c = dict(body)
                payload_c.pop("approval_receipt", None)
                payload_c.pop("approval_receipt_json", None)
                if getattr(self, "_via_bridge", False):
                    req_s = str(payload_c.get("status") or "PENDING").strip().upper()
                    payload_c["status"] = req_s if req_s in ("PENDING", "WAITING_OPERATOR") else "PENDING"
                created = app.db.ingest_comms(payload_c, restrict_ingest=True)
                self._send_json(HTTPStatus.CREATED, {"item": app.enrich_comms_item(created)})
                return

            if path.startswith("/api/comms/"):
                parts = [p for p in path.split("/") if p]
                # ["api", "comms", "<id>", "<action>"]
                if len(parts) == 4:
                    item_id, action = parts[2], parts[3]
                    item = app.db.get_comms(item_id)
                    if not item:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "comms_item_not_found"})
                        return

                    if action == "edit":
                        draft_text = str(body.get("draft_text", item["draft_text"]))
                        atts = normalize_attachments(body["attachments"]) if "attachments" in body else None
                        ctx = str(body["context_type"]).strip().lower() if "context_type" in body else None
                        updated = app.db.update_comms_draft(item_id, draft_text, atts, ctx)
                        self._send_json(HTTPStatus.OK, {"item": app.enrich_comms_item(updated)})  # type: ignore[arg-type]
                        return

                    if action == "hold":
                        updated = app.db.set_comms_status(item_id, "HELD")
                        self._send_json(HTTPStatus.OK, {"item": app.enrich_comms_item(updated)})  # type: ignore[arg-type]
                        return

                    if action == "dismiss":
                        updated = app.db.set_comms_status(item_id, "DISMISSED")
                        self._send_json(HTTPStatus.OK, {"item": app.enrich_comms_item(updated)})  # type: ignore[arg-type]
                        return

                    if action == "reopen":
                        updated = app.db.set_comms_status(item_id, "PENDING")
                        self._send_json(HTTPStatus.OK, {"item": app.enrich_comms_item(updated)})  # type: ignore[arg-type]
                        return

                    if action == "approve":
                        halted, reason, _ = app.db.is_halted()
                        if halted:
                            self._send_json(
                                HTTPStatus.LOCKED,
                                {
                                    "error": "halt_active",
                                    "message": reason or "HALT kill-switch is active; operator release required before staging.",
                                },
                            )
                            return

                        # Allow inline draft update on approve if provided
                        draft_text = str(body.get("draft_text", item["draft_text"]))
                        atts = normalize_attachments(body["attachments"]) if "attachments" in body else item["attachments"]
                        ctx = str(body.get("context_type", item["context_type"])).strip().lower()
                        if draft_text != item["draft_text"] or atts != item["attachments"] or ctx != item["context_type"]:
                            item = app.db.update_comms_draft(item_id, draft_text, atts, ctx) or item

                        pf = run_preflight(draft_text, item["platform"], atts, ctx)
                        if not pf["passed"]:
                            self._send_json(
                                HTTPStatus.BAD_REQUEST,
                                {
                                    "error": "preflight_failed",
                                    "message": "Draft failed Brand & Rule Preflight. Fix highlighted items before staging.",
                                    "preflight": pf,
                                },
                            )
                            return

                        cart = app.db.get_state("active_cartridge", "diffuser/qwen3-8b")
                        src_ref = str(item.get("source_ref") or "").strip()
                        gh_owner = apps_deck.get_github_owner()
                        gh_pat = (
                            rf"^https://github\.com/{re.escape(gh_owner)}/[A-Za-z0-9][A-Za-z0-9._-]{{0,99}}/(issues|pull)/[0-9]{{1,8}}(?:/.*)?$"
                            if gh_owner
                            else ""
                        )
                        is_live_gh = (
                            str(item.get("platform") or "").strip().lower() == "github"
                            and bool(gh_pat and re.match(gh_pat, src_ref))
                            and os.environ.get("CAVALIER_DISABLE_LIVE_GH") != "1"
                            and not bool(body.get("dry_run", False))
                        )
                        gh_comment_url = ""
                        sched_mode = "STAGE_DRY_RUN"
                        receipt_mode = "ONBOARDING_8B_STAGED_DRY_RUN"
                        auto_posted = False
                        if is_live_gh:
                            gh_code, gh_res = call_x_bridge(
                                "POST",
                                "/api/github/comment",
                                body={"url": src_ref, "body": draft_text},
                                timeout=25.0,
                            )
                            if not (gh_code == 200 and isinstance(gh_res, dict) and gh_res.get("ok")):
                                self._send_json(
                                    HTTPStatus.BAD_GATEWAY,
                                    {
                                        "error": "github_dispatch_failed",
                                        "message": (gh_res.get("reason") or gh_res.get("error") or "GitHub comment dispatch failed") if isinstance(gh_res, dict) else "GitHub comment dispatch failed",
                                        "bridge_status": gh_code,
                                    },
                                )
                                return
                            gh_comment_url = str(gh_res.get("comment_url") or src_ref)
                            sched_mode = "LIVE_GITHUB_POSTED"
                            receipt_mode = "LIVE_GITHUB_COMMENT"
                            auto_posted = True
                            app.db.log_audit("GITHUB_COMMENT_POSTED", item_id, f"Posted approved GitHub comment: {gh_comment_url}")

                        dispatch = app.db.create_dispatch(
                            platform=item["platform"],
                            target_ref=f"Reply to {item['author_handle']} ({src_ref})",
                            body=draft_text,
                            attachments=atts,
                            context_type=ctx,
                            preflight=pf,
                            cartridge_id=cart,
                            schedule_mode=sched_mode,
                            source_comms_id=item_id,
                        )
                        receipt = {
                            "receipt_id": dispatch["receipt_id"],
                            "dispatch_id": dispatch["id"],
                            "mode": receipt_mode,
                            "auto_posted": auto_posted,
                            "comment_url": gh_comment_url or None,
                            "cartridge_id": cart,
                            "approved_at": dispatch["created_at"],
                            "preflight_severity": pf["severity"],
                        }
                        updated = app.db.set_comms_status(item_id, "STAGED", approval_receipt=receipt)
                        self._send_json(
                            HTTPStatus.OK,
                            {
                                "item": app.enrich_comms_item(updated),  # type: ignore[arg-type]
                                "dispatch": dispatch,
                                "receipt": receipt,
                            },
                        )
                        return

            if path == "/api/dispatch/draft":
                prompt = str(body.get("prompt") or "").strip()
                platform = str(body.get("platform") or "x").strip().lower()
                context_type = str(body.get("context_type") or "general").strip().lower()
                attachments = normalize_attachments(body.get("attachments"))
                if not prompt:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "missing_prompt"})
                    return
                cart = app.db.get_state("active_cartridge", "diffuser/qwen3-8b")
                model = cart if cart != "diffuser/b70-prod" else "diffuser/qwen3-8b"
                sys_prompt = build_cavalier_system_prompt()
                user_prompt = (
                    f"Draft a concise {platform.upper()} post/reply for Operator.\n"
                    f"Context type: {context_type}.\n"
                    f"Rules reminder: zero em dashes, zero en dashes, call the router Diffuser (never Diffuser), "
                    f"no private IPs or internal paths, authentic homelab builder tone.\n"
                    f"Output ONLY the final draft text.\n\n"
                    f"Brief: {prompt}"
                )
                res = call_gateway_chat(
                    [{"role": "system", "content": sys_prompt}, {"role": "user", "content": user_prompt}],
                    model=model,
                    max_tokens=300,
                    temperature=0.5,
                )
                if not res["ok"]:
                    self._send_json(
                        HTTPStatus.BAD_GATEWAY,
                        {
                            "error": "draft_failed",
                            "message": res["error"] or "Diffuser gateway unavailable",
                            "backend": res["backend"],
                            "model": res["model"],
                            "latency_ms": res["latency_ms"],
                        },
                    )
                    return
                pf = run_preflight(res["content"], platform, attachments, context_type)
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "draft": res["content"],
                        "preflight": pf,
                        "backend": res["backend"],
                        "model": res["model"],
                        "latency_ms": res["latency_ms"],
                    },
                )
                return

            if path == "/api/dispatch":
                halted, reason, _ = app.db.is_halted()
                if halted:
                    self._send_json(
                        HTTPStatus.LOCKED,
                        {
                            "error": "halt_active",
                            "message": reason or "HALT kill-switch is active; outbound staging blocked.",
                        },
                    )
                    return
                platform = str(body.get("platform") or "x").strip().lower()
                if platform not in ("x", "github", "youtube"):
                    platform = "x"
                target_ref = str(body.get("target_ref") or f"{platform.upper()} Outbound").strip()
                text = str(body.get("body") or "").strip()
                attachments = normalize_attachments(body.get("attachments"))
                context_type = str(body.get("context_type") or "general").strip().lower()
                schedule_mode = str(body.get("schedule_mode") or "STAGE_DRY_RUN").strip().upper()
                scheduled_for = str(body.get("scheduled_for") or "").strip() or None

                pf = run_preflight(text, platform, attachments, context_type)
                if not pf["passed"]:
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {
                            "error": "preflight_failed",
                            "message": "Outbound draft failed Brand & Rule Preflight.",
                            "preflight": pf,
                        },
                    )
                    return

                cart = app.db.get_state("active_cartridge", "diffuser/qwen3-8b")
                created = app.db.create_dispatch(
                    platform=platform,
                    target_ref=target_ref,
                    body=text,
                    attachments=attachments,
                    context_type=context_type,
                    preflight=pf,
                    cartridge_id=cart,
                    schedule_mode=schedule_mode,
                    scheduled_for=scheduled_for,
                )
                self._send_json(HTTPStatus.CREATED, {"item": created})
                return

            if path.startswith("/api/dispatch/") and path.endswith("/cancel"):
                parts = [p for p in path.split("/") if p]
                if len(parts) == 4:
                    updated = app.db.update_dispatch_status(parts[2], "CANCELLED")
                    if not updated:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "dispatch_not_found"})
                        return
                    self._send_json(HTTPStatus.OK, {"item": updated})
                    return

            if path == "/api/chat":
                if self._halt_blocked("CHAT_BLOCKED", "chat", "HALT is active. Release HALT before sending messages to Cavalier."):
                    return
                message = str(body.get("message") or "").strip()
                if not message:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "empty_message"})
                    return
                raw_mode = str(body.get("mode") or "direct").strip().lower()
                mode = raw_mode if raw_mode in ("direct", "challenge", "investigate", "council") else "direct"
                slash_cmd = str(body.get("slash_command") or "").strip().lower()
                if not slash_cmd and message.startswith("/"):
                    first_tok = message.split(None, 1)[0].lower()
                    if first_tok in ("/investigate", "/challenge", "/council", "/autoreply", "/pulse", "/distill", "/brief", "/wake", "/cli"):
                        slash_cmd = first_tok
                if slash_cmd == "/investigate" or slash_cmd == "/autoreply":
                    mode = "investigate"
                elif slash_cmd == "/challenge":
                    mode = "challenge"
                elif slash_cmd == "/council":
                    mode = "council"
                ctx_refs = [str(r).strip()[:40] for r in (body.get("context_refs") or []) if str(r).strip()][:12] if isinstance(body.get("context_refs"), list) else []
                explicit_url = str(body.get("target_url") or "").strip()

                history = app.db.list_chat_messages(16)
                display_msg = str(body.get("display_message") or message).strip()
                op_meta = {"mode": mode, "slash_command": slash_cmd, "context_refs": ctx_refs}
                op_msg = app.db.add_chat_message("operator", display_msg, backend="operator", model="", latency_ms=0, meta=op_meta)
                cart = app.db.get_state("active_cartridge", "diffuser/qwen3-8b")

                def _run_structured_chat() -> tuple[int, dict[str, Any]]:
                    t0_s = time.monotonic()
                    if slash_cmd == "/wake":
                        rest = message[len("/wake"):].strip() if message.lower().startswith("/wake") else message
                        toks = rest.split(None, 1)
                        req_node = (toks[0] if toks else "").strip().lower()
                        req_reason = (toks[1] if len(toks) > 1 else "Interactive session").strip()[:160]
                        pwr = app.power_hub.get_power_status()
                        matched = next((n for n in (pwr.get("nodes") or []) if n.get("id") == req_node), None)
                        valid_node = bool(req_node and _POWER_NODE_RE.match(req_node))
                        elapsed_w = int((time.monotonic() - t0_s) * 1000)
                        conf_card = {
                            "action": "power_wake",
                            "node": req_node if valid_node else "",
                            "current_state": (matched.get("state") if matched else "unknown"),
                            "power_mode": (matched.get("power_mode") if matched else "unknown"),
                            "can_wake": bool(matched.get("can_wake")) if matched else False,
                            "reason": req_reason or "Interactive session",
                            "lease_mins": 60,
                            "endpoint": "/api/fleet/power/wake",
                            "auto_fired": False,
                            "online": bool(pwr.get("online")),
                        }
                        meta_w = {
                            "mode": mode,
                            "slash_command": "/wake",
                            "context_refs": ctx_refs,
                            "challenge": None,
                            "council": None,
                            "tool_trace": [{
                                "step": 1,
                                "tool": "power_status_preview",
                                "target": req_node or "fleet",
                                "status": "ok" if pwr.get("online") else "degraded",
                                "ms": elapsed_w,
                                "summary": "Read-only WoL preview; requires explicit button confirmation.",
                            }],
                            "budget": {"probes_used": 1, "max_probes": 8, "elapsed_ms": elapsed_w, "approx_tokens": 0},
                            "case_id": "",
                            "no_reply_reason": "",
                            "draft_text": "",
                            "preflight": None,
                            "power_confirmation": conf_card,
                        }
                        if not valid_node:
                            avail = ", ".join(n["id"] for n in (pwr.get("nodes") or [])) or "none"
                            summary = f"Usage: /wake <node> [reason]. Known nodes: {avail}. No wake packet was sent."
                        else:
                            summary = (
                                f"Wake preview for '{req_node}' (state={conf_card['current_state']}, mode={conf_card['power_mode']}). "
                                "No WoL packet was sent automatically; use the confirmation button to wake."
                            )
                        cmsg = app.db.add_chat_message("cavalier", summary, backend="power_hub", model="deterministic", latency_ms=elapsed_w, meta=meta_w)
                        return 200, {"operator_message": op_msg, "reply": cmsg, "meta": meta_w, "ok": True}

                    if slash_cmd == "/cli":
                        rest = message[len("/cli"):].strip() if message.lower().startswith("/cli") else message
                        toks = rest.split(None, 1)
                        req_agent = (toks[0] if toks else "").strip()
                        req_prompt = (toks[1] if len(toks) > 1 else "").strip()
                        ws_slug = str(body.get("workspace_slug") or "").strip()
                        if not ws_slug:
                            cat = app.cli_agents.catalog()
                            ws_list = cat.get("workspaces") or []
                            if ws_list:
                                ws_slug = ws_list[0]
                        st_d, res_d = app.cli_agents.dispatch({
                            "agent_id": req_agent,
                            "workspace_slug": ws_slug,
                            "prompt": req_prompt,
                            "profile": "read_only",
                            "case_id": str(body.get("case_id") or "").strip(),
                        })
                        elapsed_c = int((time.monotonic() - t0_s) * 1000)
                        run_obj = res_d.get("run") if isinstance(res_d, dict) else None
                        meta_c = {
                            "mode": mode,
                            "slash_command": "/cli",
                            "context_refs": ctx_refs,
                            "challenge": None,
                            "council": None,
                            "tool_trace": [{
                                "step": 1,
                                "tool": f"cli_agent:{req_agent or 'unknown'}",
                                "target": ws_slug or req_agent or "cli",
                                "status": "ok" if st_d in (200, 202) else "error",
                                "ms": elapsed_c,
                                "summary": (f"Dispatched {run_obj['id']} (read_only)" if run_obj else str(res_d.get("error") or "dispatch_failed")),
                            }],
                            "budget": {"probes_used": 1, "max_probes": 8, "elapsed_ms": elapsed_c, "approx_tokens": 0},
                            "case_id": str(body.get("case_id") or "").strip(),
                            "no_reply_reason": "",
                            "draft_text": "",
                            "preflight": None,
                            "cli_run": run_obj,
                        }
                        if st_d in (200, 202) and run_obj:
                            summary = f"Dispatched read-only CLI run {run_obj['id']} on {req_agent} (workspace={ws_slug or 'none'})."
                            cmsg = app.db.add_chat_message("cavalier", summary, backend="cli_agents", model=req_agent, latency_ms=elapsed_c, meta=meta_c)
                            return 200, {"operator_message": op_msg, "reply": cmsg, "meta": meta_c, "run": run_obj, "ok": True}
                        return st_d, res_d

                    if slash_cmd == "/pulse":
                        st_p, res_p = app.automations.run_pulse(dry_run=True, max_items=5)
                        elapsed_p = int((time.monotonic() - t0_s) * 1000)
                        meta_p = {
                            "mode": mode,
                            "slash_command": "/pulse",
                            "context_refs": ctx_refs,
                            "challenge": None,
                            "council": None,
                            "tool_trace": [{
                                "step": 1,
                                "tool": "automation_pulse",
                                "target": "enabled_runbooks",
                                "status": "ok" if st_p == 200 else "error",
                                "ms": elapsed_p,
                                "summary": f"surfaced={res_p.get('surfaced', 0)} no_reply={res_p.get('no_reply', 0)} deduped={res_p.get('deduped', 0)}",
                            }],
                            "budget": {"probes_used": 1, "max_probes": 8, "elapsed_ms": elapsed_p, "approx_tokens": 0},
                            "case_id": "",
                            "no_reply_reason": "quiet_pulse" if res_p.get("surfaced", 0) == 0 else "",
                            "draft_text": "",
                            "preflight": None,
                            "pulse": res_p,
                        }
                        summary = (
                            f"Dry-run pulse complete: surfaced={res_p.get('surfaced', 0)}, "
                            f"no_reply={res_p.get('no_reply', 0)}, deduped={res_p.get('deduped', 0)}."
                        )
                        cmsg = app.db.add_chat_message("cavalier", summary, backend="investigator", model="deterministic", latency_ms=elapsed_p, meta=meta_p)
                        return 200, {"operator_message": op_msg, "reply": cmsg, "meta": meta_p, "ok": True}

                    inv_payload = {
                        "target_url": explicit_url or (extract_allowed_urls(message)[0] if extract_allowed_urls(message) else ""),
                        "prompt": message,
                        "mode": mode,
                        "context_refs": ctx_refs,
                    }
                    st_i, res_i = app.automations.investigate(inv_payload)
                    if st_i != 200 or not isinstance(res_i.get("case"), dict):
                        return st_i, res_i
                    case_obj = res_i["case"]
                    ch = case_obj.get("challenge") or {}
                    meta_i = {
                        "mode": mode,
                        "slash_command": slash_cmd,
                        "context_refs": ctx_refs,
                        "challenge": ch,
                        "council": case_obj.get("council") or {},
                        "tool_trace": case_obj.get("tool_trace") or [],
                        "budget": case_obj.get("budget") or {},
                        "case_id": case_obj["id"],
                        "no_reply_reason": str(ch.get("no_reply_reason") or ""),
                        "draft_text": case_obj.get("draft_text") or "",
                        "preflight": case_obj.get("preflight") or {},
                        "approval_digest": case_obj.get("approval_digest") or "",
                    }
                    verdict = case_obj.get("verdict") or "REPLY_WITH_RECEIPTS"
                    if verdict == "NO_REPLY_STAY_SILENT":
                        content_txt = (
                            f"Dossier {case_obj['id']} verdict: NO_REPLY_STAY_SILENT "
                            f"({ch.get('no_reply_reason') or 'silence preferred'}). "
                            f"Hidden premise: {ch.get('hidden_premise', '')}"
                        ).strip()
                    else:
                        content_txt = (
                            f"Dossier {case_obj['id']} verdict: {verdict}.\n"
                            f"{case_obj.get('draft_text') or ch.get('authentic_addition') or ''}"
                        ).strip()
                    elapsed_i = int((time.monotonic() - t0_s) * 1000)
                    cmsg = app.db.add_chat_message("cavalier", content_txt, backend="investigator", model=cart, latency_ms=elapsed_i, meta=meta_i)
                    return 200, {"operator_message": op_msg, "reply": cmsg, "meta": meta_i, "case": case_obj, "ok": True}

                if mode in ("challenge", "investigate", "council") or slash_cmd in ("/pulse", "/wake", "/cli"):
                    if body.get("async"):
                        job_id = f"CHAT-{secrets.token_hex(6).upper()}"
                        with app.chat_jobs_lock:
                            app.chat_jobs[job_id] = {"status": "running", "reply": None, "error": "", "degraded_fallback": False, "fallback_notice": ""}

                        def _run_struct_bg() -> None:
                            try:
                                st_s, res_s = _run_structured_chat()
                                with app.chat_jobs_lock:
                                    app.chat_jobs[job_id] = {
                                        "status": "done" if st_s == 200 else "error",
                                        "reply": res_s.get("reply"),
                                        "meta": res_s.get("meta"),
                                        "error": "" if st_s == 200 else str(res_s.get("error") or "chat_error"),
                                        "degraded_fallback": False,
                                        "fallback_notice": "",
                                    }
                            except Exception as exc:
                                with app.chat_jobs_lock:
                                    app.chat_jobs[job_id] = {"status": "error", "reply": None, "error": str(exc)}

                        threading.Thread(target=_run_struct_bg, name=f"chat-{job_id}", daemon=True).start()
                        self._send_json(HTTPStatus.OK, {"ok": True, "pending": True, "job_id": job_id, "operator_message": op_msg})
                        return
                    st_s, res_s = _run_structured_chat()
                    self._send_json(st_s, res_s)
                    return

                if body.get("async"):
                    job_id = f"CHAT-{secrets.token_hex(6).upper()}"
                    with app.chat_jobs_lock:
                        # Prune old completed jobs beyond 30 entries
                        if len(app.chat_jobs) > 30:
                            for old_k in list(app.chat_jobs.keys())[:-20]:
                                app.chat_jobs.pop(old_k, None)
                        app.chat_jobs[job_id] = {"status": "running", "reply": None, "error": "", "degraded_fallback": False, "fallback_notice": ""}

                    def _run_chat_bg() -> None:
                        try:
                            rep = call_cavalier_chat(message, history, active_cartridge=cart)
                            if rep.get("ok"):
                                direct_meta = {
                                    "mode": mode,
                                    "slash_command": slash_cmd,
                                    "context_refs": ctx_refs,
                                    "challenge": None,
                                    "council": None,
                                    "tool_trace": [],
                                    "budget": {"probes_used": 0, "max_probes": 8, "elapsed_ms": int(rep.get("latency_ms") or 0), "approx_tokens": max(1, len(rep.get("content") or "") // 4)},
                                    "case_id": "",
                                    "no_reply_reason": "",
                                    "draft_text": "",
                                    "preflight": None,
                                }
                                cmsg = app.db.add_chat_message(
                                    "cavalier",
                                    rep["content"],
                                    backend=rep["backend"],
                                    model=rep["model"],
                                    latency_ms=rep["latency_ms"],
                                    thinking=rep.get("thinking"),
                                    meta=direct_meta,
                                )
                                with app.chat_jobs_lock:
                                    app.chat_jobs[job_id] = {
                                        "status": "done",
                                        "reply": cmsg,
                                        "meta": direct_meta,
                                        "error": "",
                                        "degraded_fallback": bool(rep.get("degraded_fallback")),
                                        "fallback_notice": str(rep.get("fallback_notice") or ""),
                                    }
                            else:
                                err_txt = str(rep.get("error") or "Model unavailable")
                                cmsg = app.db.add_chat_message(
                                    "system",
                                    f"Cavalier link error: {err_txt}",
                                    backend="error",
                                    model="",
                                    latency_ms=rep.get("latency_ms"),
                                    meta=op_meta,
                                )
                                with app.chat_jobs_lock:
                                    app.chat_jobs[job_id] = {
                                        "status": "done",
                                        "reply": cmsg,
                                        "error": err_txt,
                                        "degraded_fallback": bool(rep.get("degraded_fallback")),
                                        "fallback_notice": str(rep.get("fallback_notice") or ""),
                                    }
                        except Exception as exc:
                            with app.chat_jobs_lock:
                                app.chat_jobs[job_id] = {"status": "error", "reply": None, "error": str(exc)}

                    threading.Thread(target=_run_chat_bg, name=f"chat-{job_id}", daemon=True).start()
                    self._send_json(
                        HTTPStatus.OK,
                        {"ok": True, "pending": True, "job_id": job_id, "operator_message": op_msg},
                    )
                    return
                reply = call_cavalier_chat(message, history, active_cartridge=cart)
                if reply["ok"]:
                    direct_meta = {
                        "mode": mode,
                        "slash_command": slash_cmd,
                        "context_refs": ctx_refs,
                        "challenge": None,
                        "council": None,
                        "tool_trace": [],
                        "budget": {"probes_used": 0, "max_probes": 8, "elapsed_ms": int(reply.get("latency_ms") or 0), "approx_tokens": max(1, len(reply.get("content") or "") // 4)},
                        "case_id": "",
                        "no_reply_reason": "",
                        "draft_text": "",
                        "preflight": None,
                    }
                    cav_msg = app.db.add_chat_message(
                        "cavalier",
                        reply["content"],
                        backend=reply["backend"],
                        model=reply["model"],
                        latency_ms=reply["latency_ms"],
                        thinking=reply.get("thinking"),
                        meta=direct_meta,
                    )
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "operator_message": op_msg,
                            "reply": cav_msg,
                            "meta": direct_meta,
                            "ok": True,
                            "degraded_fallback": bool(reply.get("degraded_fallback")),
                            "fallback_notice": str(reply.get("fallback_notice") or ""),
                        },
                    )
                else:
                    err_text = f"Backend unavailable ({reply['backend']}): {reply['error']}"
                    sys_msg = app.db.add_chat_message(
                        "system",
                        err_text,
                        backend=reply["backend"],
                        model=reply["model"],
                        latency_ms=reply["latency_ms"],
                        meta=op_meta,
                    )
                    self._send_json(
                        HTTPStatus.OK,
                        {"operator_message": op_msg, "reply": sys_msg, "meta": op_meta, "ok": False, "error": reply["error"]},
                    )
                return

            if path == "/api/system/cartridge":
                cart_id = str(body.get("cartridge_id") or "").strip()
                entry = next((c for c in CARTRIDGE_CATALOG if c["id"] == cart_id), None)
                if not entry:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "unknown_cartridge"})
                    return
                if not entry["selectable"]:
                    self._send_json(
                        HTTPStatus.CONFLICT,
                        {"error": "cartridge_unavailable", "message": entry["notes"]},
                    )
                    return
                app.db.set_state("active_cartridge", cart_id)
                app.db.log_audit("CARTRIDGE_SELECT", cart_id, f"Operator selected cartridge {entry['label']}")
                self._send_json(HTTPStatus.OK, {"active_cartridge": cart_id, "cartridge": entry})
                return

            if path == "/api/comms/clear-samples":
                deleted = app.db.clear_sample_comms()
                self._send_json(HTTPStatus.OK, {"deleted": deleted})
                return

            if path == "/api/memory/teach":
                statement = str(body.get("statement") or "").strip()
                if not statement or len(statement) < 4:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "empty_statement", "message": "Enter a fact or rule to teach Cavalier."})
                    return
                title = str(body.get("title") or statement[:80]).strip() or "Operator teaching"
                ok_ep, res_ep = thaladex_mcp_call(
                    "memory_add_episode",
                    {
                        "layer": "cavalier",
                        "corpus": "cavalier",
                        "source": "cavalier-mfd",
                        "title": title[:256],
                        "content": statement[:4096],
                        "extract": False,
                    },
                )
                if not ok_ep:
                    app.db.log_audit("MEMORY_TEACH", "thaladex:cavalier", "ok=False (episode)")
                    self._send_json(HTTPStatus.BAD_GATEWAY, res_ep)
                    return
                ep_payload = res_ep.get("result") if isinstance(res_ep, dict) else {}
                ep_id = None
                if isinstance(ep_payload, dict):
                    ep_id = ep_payload.get("episode_id") or ep_payload.get("id")
                    if ep_id is None and isinstance(ep_payload.get("episode"), dict):
                        ep_id = ep_payload["episode"].get("id")
                try:
                    ep_id_int = int(ep_id) if ep_id is not None else 0
                except (TypeError, ValueError):
                    ep_id_int = 0
                if ep_id_int < 1:
                    app.db.log_audit("MEMORY_TEACH", "thaladex:cavalier", "ok=True (episode_only)")
                    self._send_json(HTTPStatus.OK, {"ok": True, "episode": res_ep, "statement": statement})
                    return
                ok_t, res_t = thaladex_mcp_call(
                    "memory_add_fact",
                    {
                        "episode_id": ep_id_int,
                        "statement": statement[:4096],
                        "confidence": 0.95,
                        "status": "active",
                        "auto_supersede": True,
                    },
                )
                app.db.log_audit("MEMORY_TEACH", "thaladex:cavalier", f"ok={ok_t} ep={ep_id_int}")
                if ok_t:
                    self._send_json(HTTPStatus.OK, {"ok": True, "episode_id": ep_id_int, "result": res_t.get("result") if isinstance(res_t, dict) else res_t})
                else:
                    self._send_json(HTTPStatus.BAD_GATEWAY, res_t)
                return

            if path == "/api/memory/block":
                block_key = str(body.get("block_key") or "").strip()
                content = str(body.get("content") or "").strip()
                if not block_key or not content:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid_block", "message": "block_key and content required."})
                    return
                ok_b, res_b = thaladex_mcp_call(
                    "memory_block_set",
                    {
                        "namespace": "cavalier",
                        "block_key": block_key,
                        "content": content,
                        "max_chars": 4096,
                    },
                )
                app.db.log_audit("MEMORY_BLOCK_SET", f"cavalier/{block_key}", f"ok={ok_b}")
                self._send_json(HTTPStatus.OK if ok_b else HTTPStatus.BAD_GATEWAY, res_b)
                return

            if path == "/api/social/metrics/snapshot":
                if self._halt_blocked("METRICS_SNAPSHOT_BLOCKED", "metrics", "HALT is active. Release HALT before snapshotting metrics."):
                    return
                surfaces = body.get("surfaces") if isinstance(body.get("surfaces"), list) else None
                ov_data = body.get("override_data") if (not getattr(self, "_via_bridge", False) and isinstance(body.get("override_data"), dict)) else None
                res_m = app.metrics.take_snapshot(surfaces=surfaces, override_data=ov_data)
                app.db.log_audit("METRICS_SNAPSHOT", "metrics", f"quiet={res_m.get('quiet')} alerts={len(res_m.get('milestone_alerts') or [])}")
                self._send_json(HTTPStatus.OK, res_m)
                return

            if path == "/api/social/ingest":
                items = body.get("items")
                if not isinstance(items, list):
                    items = [body]
                sanitized_items = []
                for raw_it in items:
                    if not isinstance(raw_it, dict):
                        continue
                    c = dict(raw_it)
                    for sens in ("proof_preflight", "proof_preflight_json", "laya_verdict", "laya_verdict_json", "approval_receipt", "approval_receipt_json", "final_text", "shipped_at_utc", "live_url"):
                        c.pop(sens, None)
                    sanitized_items.append(c)
                res = app.db.ingest_social_items(sanitized_items, allow_privileged=False)
                self._send_json(HTTPStatus.OK, {"ok": True, **res, "counts": app.db.count_social_badges()})
                return

            if path == "/api/social/media/upload":
                allowed_exts = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".mp4", ".mov", ".webm"}
                raw_hdr_name = str(self.headers.get("X-Filename") or body.get("filename") or "").strip()
                fname = Path(raw_hdr_name or "upload.png").name
                safe_name = "".join(ch for ch in fname if ch.isalnum() or ch in "._-").strip("._")
                if not safe_name or ".." in safe_name:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid_filename", "message": "Invalid filename."})
                    return
                ext = Path(safe_name).suffix.lower()
                if ext not in allowed_exts:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "bad_type", "message": "Unsupported media extension."})
                    return
                if "_raw_bytes" in body:
                    raw = bytes(body["_raw_bytes"])
                else:
                    b64_data = str(body.get("data_b64") or "")
                    if "," in b64_data:
                        b64_data = b64_data.split(",", 1)[1]
                    try:
                        raw = base64.b64decode(b64_data, validate=True)
                    except Exception:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": "bad_base64", "message": "Invalid upload data."})
                        return
                if not raw or len(raw) > 16 * 1024 * 1024:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "bad_size", "message": "Media must be under 16 MiB."})
                    return
                mdir = app.media_dir
                mdir.mkdir(parents=True, exist_ok=True)
                dest = (mdir.resolve() / safe_name).resolve()
                if not dest.is_relative_to(mdir.resolve()):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid_path"})
                    return
                flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | (os.O_NOFOLLOW if hasattr(os, "O_NOFOLLOW") else 0)
                fd = os.open(str(dest), flags, 0o644)
                with os.fdopen(fd, "wb") as fh:
                    fh.write(raw)
                app.db.log_audit("SOCIAL_MEDIA_UPLOAD", safe_name, f"{len(raw)} bytes")
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True, "name": safe_name, "filename": safe_name, "path": str(dest), "bytes": len(raw), "url": f"/api/social/media/{urllib.parse.quote(safe_name)}"},
                )
                return

            if path == "/api/social/new":
                is_bridge = getattr(self, "_via_bridge", False)
                text = str(body.get("user_reply") or body.get("text") or "").strip()
                source_url = str(body.get("source_url") or "").strip()
                from ..core.config import load_persona, persona_handle
                default_h = persona_handle(load_persona())
                author = str(body.get("author_handle") or default_h).strip()
                source_text = str(body.get("source_text") or "Original post drafted by Operator").strip()
                platform = str(body.get("platform") or "x").strip().lower()
                kind = str(body.get("kind") or ("comment" if source_url else "studio")).strip()
                fmt = str(body.get("format_kind") or "post").strip().lower()
                article_title = str(body.get("article_title") or "").strip()
                cover_path = str(body.get("cover_path") or "").strip()
                req_status = str(body.get("status") or ("SAVED" if kind == "studio" else ("DRAFTING" if text else "INBOX"))).strip().upper()
                pf = run_preflight(
                    text=text,
                    platform=platform,
                    attachments=str(body.get("media_path") or "").strip(),
                    item_kind=fmt,
                    author_handle=author,
                    cover_path=cover_path,
                )
                if not is_bridge and req_status in ("QUEUED", "SCHEDULED", "SHAKER_QUEUED") and not pf["ok"]:
                    self._send_json(HTTPStatus.CONFLICT, {"ok": False, "error": "preflight_failed", "preflight": pf})
                    return
                if is_bridge and req_status not in ("INBOX", "SCOUT", "DRAFTING", "SAVED", "WAITING_OPERATOR"):
                    req_status = "SAVED" if kind == "studio" else "INBOX"
                res = app.db.ingest_social_items(
                    [
                        {
                            "platform": platform,
                            "kind": kind,
                            "author_handle": author,
                            "author_name": author,
                            "source_text": source_text,
                            "source_url": source_url,
                            "user_reply": text,
                            "media_path": str(body.get("media_path") or "").strip(),
                            "niche_tag": str(body.get("niche_tag") or ("Studio Draft" if kind == "studio" else "")).strip(),
                            "format_kind": fmt,
                            "article_title": article_title,
                            "cover_path": cover_path,
                            "status": req_status,
                        }
                    ],
                    allow_privileged=not is_bridge,
                )
                item = app.db.get_social_item(res["ids"][0]) if res["ids"] else None
                if item:
                    app.db.update_social_item(item["id"], {"proof_preflight_json": json.dumps(pf)})
                    item = app.db.get_social_item(item["id"])
                self._send_json(HTTPStatus.OK, {"ok": True, "item": item, "preflight": pf, "counts": app.db.count_social_badges()})
                return

            if path == "/api/social/session-check":
                code_x, res_x = call_x_bridge("POST", "/api/x/session/check", body={}, timeout=35.0)
                app.db.log_audit("SOCIAL_SESSION_CHECK", "x", f"HTTP {code_x} state={res_x.get('session_state')}")
                self._send_json(HTTPStatus.OK if code_x in (200, 409) else code_x, res_x)
                return

            if path == "/api/social/fetch":
                mode = str(body.get("mode") or "mentions").strip()
                url = str(body.get("url") or "").strip()
                limit = arg_int(body.get("limit"), 12, 1, 15, "limit")
                if self._halt_blocked("SOCIAL_FETCH_BLOCKED", mode[:40], "HALT is active. Release HALT before pulling from X."):
                    return
                code_x, res_x = call_x_bridge(
                    "POST",
                    "/api/x/fetch",
                    body={"mode": mode, "url": url, "limit": limit, "manual_override": bool(body.get("manual_override", True)), "override_window": bool(body.get("override_window", False))},
                    timeout=95.0,
                )
                ingested = {"added": 0, "skipped": 0, "ids": []}
                if code_x == 200 and res_x.get("ok") and isinstance(res_x.get("items"), list):
                    ingested = app.db.ingest_social_items(res_x["items"])
                self._send_json(
                    HTTPStatus.OK if code_x == 200 else code_x,
                    {**res_x, "ingested": ingested, "counts": app.db.count_social_badges()},
                )
                return

            if path == "/api/social/sync-live-posts":
                if self._halt_blocked("SOCIAL_SYNC_BLOCKED", None, "HALT is active. Release HALT before syncing live X posts."):
                    return
                from ..core.config import load_persona, persona_handle
                own_h = persona_handle(load_persona())
                code_x, res_x = call_x_bridge("POST", "/api/x/profile-posts", body={"handle": own_h.lstrip("@"), "limit": 20, "manual_override": True, "override_window": bool(body.get("override_window", False))}, timeout=60.0)
                if code_x != 200 or not res_x.get("ok"):
                    self._send_json(code_x, res_x)
                    return
                synced = app.db.upsert_live_posts(res_x.get("items") or [])
                app.db.log_audit("SOCIAL_SYNC_LIVE_X", own_h, f"Cached {synced} live post(s) for duplicate guard")
                self._send_json(HTTPStatus.OK, {"ok": True, "synced": synced})
                return

            if path == "/api/social/shaker":
                if (body.get("armed") or body.get("reshake")) and self._halt_blocked(
                        "SOCIAL_SHAKER_BLOCKED", "shaker", "HALT is active. Release HALT before arming the Shaker."):
                    return
                if "armed" in body:
                    armed_val = "1" if body["armed"] else "0"
                    app.db.set_state("social_shaker_armed", armed_val)
                    app.db.log_audit("SOCIAL_SHAKER_TOGGLE", "shaker", f"armed={armed_val}")
                if "auto_fetch" in body:
                    af_val = "1" if body["auto_fetch"] else "0"
                    app.db.set_state("social_auto_fetch", af_val)
                if body.get("reset_circuit"):
                    call_x_bridge("POST", "/api/x/circuit/reset", body={}, timeout=5.0)
                if body.get("reshake"):
                    app.db.reschedule_shaker_queue()
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "shaker_armed": app.db.get_state("social_shaker_armed", "1") == "1",
                        "auto_fetch": app.db.get_state("social_auto_fetch", "0") == "1",
                        "x_bridge": probe_x_bridge(),
                        "queue": app.db.list_social_items("queue"),
                    },
                )
                return

            if path == "/api/social/check-duplicate":
                txt = str(body.get("text") or "").strip()
                match = app.db.find_already_posted_match(txt) if txt else None
                self._send_json(HTTPStatus.OK, {"ok": True, "already_posted": bool(match), "match": match})
                return

            if path == "/api/social/bulk-archive":
                req_status = str(body.get("status") or "ARCHIVED").strip().upper()
                if req_status != "ARCHIVED":
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_archive_status"})
                    return
                ids = body.get("ids") if isinstance(body.get("ids"), list) else []
                bucket = str(body.get("bucket") or "").strip().lower()
                archived_ids: list[str] = []
                if ids:
                    for raw_id in ids[:100]:
                        iid = str(raw_id).strip()
                        if iid and app.db.update_social_item(iid, {"status": "ARCHIVED"}):
                            archived_ids.append(iid)
                elif bucket in ("scout", "inbox"):
                    targets = app.db.list_social_items(bucket)
                    for it in targets:
                        if it.get("status") not in ("QUEUED", "SHIPPING", "SHIPPED"):
                            if app.db.update_social_item(it["id"], {"status": "ARCHIVED"}):
                                archived_ids.append(it["id"])
                else:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "ids_or_bucket_required"})
                    return
                app.db.log_audit("SOCIAL_BULK_ARCHIVE", bucket or "selected", f"Archived {len(archived_ids)} item(s)")
                self._send_json(HTTPStatus.OK, {"ok": True, "archived_count": len(archived_ids), "archived_ids": archived_ids, "counts": app.db.count_social_badges()})
                return

            if path == "/api/social/thread/reorder":
                is_bridge = getattr(self, "_via_bridge", False)
                if is_bridge and self._halt_blocked("SOCIAL_REORDER_BLOCKED", "reorder", "HALT is active. Release HALT before modifying threads."):
                    return
                tkey = str(body.get("thread_key") or "").strip()
                oids = body.get("ordered_ids")
                if not tkey or not isinstance(oids, list) or not oids:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid_reorder", "message": "thread_key and ordered_ids required."})
                    return
                locked_statuses = {"QUEUED", "SHAKER_QUEUED", "APPROVED", "SHIPPED", "POSTED", "ARCHIVED"}
                str_oids = [str(x).strip() for x in oids if str(x).strip()]
                for oid in str_oids:
                    row = app.db.get_social_item(oid)
                    if not row:
                        self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "not_found", "item_id": oid})
                        return
                    if str(row.get("niche_tag") or "").strip() != tkey:
                        self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "thread_membership_mismatch", "item_id": oid})
                        return
                    if is_bridge and str(row.get("status") or "").upper() in locked_statuses:
                        self._send_json(HTTPStatus.CONFLICT, {"ok": False, "error": "item_locked", "item_id": oid})
                        return
                edits = body.get("edits")
                if isinstance(edits, dict):
                    for eid, edata in edits.items():
                        if not isinstance(edata, dict):
                            continue
                        eid_s = str(eid).strip()
                        row = app.db.get_social_item(eid_s)
                        if not row:
                            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "not_found", "item_id": eid_s})
                            return
                        if str(row.get("niche_tag") or "").strip() != tkey:
                            self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "thread_membership_mismatch", "item_id": eid_s})
                            return
                        if is_bridge and str(row.get("status") or "").upper() in locked_statuses:
                            self._send_json(HTTPStatus.CONFLICT, {"ok": False, "error": "item_locked", "item_id": eid_s})
                            return
                        upd: dict[str, Any] = {}
                        content_changed = False
                        if "user_reply" in edata:
                            upd["user_reply"] = str(edata["user_reply"])
                            if not is_bridge:
                                upd["final_text"] = str(edata["user_reply"])
                            content_changed = True
                        if "media_path" in edata:
                            from .db import _safe_media_path_value
                            raw_mp = str(edata["media_path"] or "").strip()
                            if raw_mp:
                                clean_mp = _safe_media_path_value(raw_mp)
                                if not clean_mp:
                                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_media_path"})
                                    return
                                upd["media_path"] = clean_mp
                            else:
                                upd["media_path"] = ""
                            content_changed = True
                        if content_changed:
                            upd["proofed_reply"] = ""
                            upd["proof_preflight_json"] = "{}"
                            upd["laya_verdict_json"] = "{}"
                        if upd:
                            app.db.update_social_item(eid_s, upd)
                cnt = app.db.reorder_studio_thread(tkey, str_oids)
                self._send_json(HTTPStatus.OK, {"ok": True, "reordered": cnt})
                return

            if path == "/api/social/niches":
                niches = body.get("niches")
                if not isinstance(niches, list):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid_niches", "message": "niches array required."})
                    return
                saved = app.db.set_social_niches(niches)
                self._send_json(HTTPStatus.OK, {"ok": True, "niches": saved})
                return

            if path == "/api/social/scout":
                # Gentle 1-niche (or custom query) scout inside NL active hours
                custom_q = str(body.get("query") or "").strip()
                niche_id = str(body.get("niche_id") or "").strip()
                mode = str(body.get("mode") or "top").strip()
                limit = arg_int(body.get("limit"), 18, 1, 25, "limit")
                if self._halt_blocked("SOCIAL_SCOUT_BLOCKED", None, "HALT is active. Release HALT before scouting X."):
                    return
                niches = app.db.get_social_niches()
                niche_tag = str(body.get("niche_tag") or "").strip()
                query = custom_q
                if not query:
                    chosen = None
                    if niche_id:
                        chosen = next((n for n in niches if n.get("id") == niche_id), None)
                    if not chosen:
                        enabled = [n for n in niches if n.get("enabled", True)]
                        if enabled:
                            # Rotate organically across enabled niches
                            rot = int(app.db.get_state("social_scout_rot", "0") or "0")
                            chosen = enabled[rot % len(enabled)]
                            app.db.set_state("social_scout_rot", str(rot + 1))
                    if not chosen:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": "no_niche", "message": "Enable at least one niche or enter a search query."})
                        return
                    query = str(chosen["query"])
                    niche_tag = str(chosen["label"])
                    mode = str(chosen.get("mode") or mode)
                else:
                    niche_tag = niche_tag or query[:40]

                code_x, res_x = call_x_bridge(
                    "POST",
                    "/api/x/search",
                    body={"query": query, "mode": mode, "niche_tag": niche_tag, "limit": limit, "manual_override": bool(body.get("manual_override", True)), "override_window": bool(body.get("override_window", False))},
                    timeout=95.0,
                )
                if code_x != 200 or not res_x.get("ok"):
                    self._send_json(code_x, res_x)
                    return
                raw_items = res_x.get("items") or []
                cart = app.db.get_state("active_cartridge", "diffuser/qwen3-8b")
                ranked = score_and_angle_scout_items(raw_items, active_cartridge=cart)
                ingested = app.db.ingest_social_items(ranked) if ranked else {"added": 0, "skipped": 0, "ids": []}
                app.db.log_audit("SOCIAL_SCOUT", niche_tag, f"found={len(raw_items)} ranked={len(ranked)} added={ingested['added']}")
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "niche_tag": niche_tag,
                        "query": query,
                        "found": len(raw_items),
                        "ranked": len(ranked),
                        "ingested": ingested,
                        "counts": app.db.count_social_badges(),
                    },
                )
                return

            if path == "/api/social/window-override":
                enabled = bool(body.get("enabled", False))
                minutes = arg_int(body.get("minutes"), 120, 5, 720, "minutes") if enabled else 0
                if self._halt_blocked("SOCIAL_WINDOW_OVERRIDE_BLOCKED", "override", "HALT is active. Release HALT before changing X window override."):
                    return
                code_ov, res_ov = set_window_override(enabled=enabled, minutes=minutes)
                app.db.log_audit(
                    "SOCIAL_WINDOW_OVERRIDE",
                    "enabled" if enabled else "cleared",
                    f"minutes={minutes} ok={bool(res_ov.get('ok'))}",
                )
                self._send_json(code_ov, res_ov)
                return

            if path == "/api/social/search":
                query = str(body.get("query") or "").strip()
                if not query:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "missing_query", "message": "query is required."})
                    return
                if self._halt_blocked("SOCIAL_SEARCH_BLOCKED", query[:40], "HALT is active. Release HALT before searching X."):
                    return
                code_x, res_x = call_x_bridge(
                    "POST",
                    "/api/x/search",
                    body={
                        "query": query,
                        "mode": str(body.get("mode") or "top").strip(),
                        "niche_tag": str(body.get("niche_tag") or query[:40]).strip(),
                        "limit": arg_int(body.get("limit"), 15, 1, 25, "limit"),
                        "manual_override": bool(body.get("manual_override", True)),
                        "override_window": bool(body.get("override_window", False)),
                    },
                    timeout=95.0,
                )
                self._send_json(HTTPStatus.OK if code_x == 200 else code_x, res_x)
                return

            if path == "/api/social/profile-posts":
                from ..core.config import load_persona, persona_handle
                handle = str(body.get("handle") or persona_handle(load_persona())).strip().lstrip("@")
                if self._halt_blocked("SOCIAL_PROFILE_BLOCKED", handle[:40], "HALT is active. Release HALT before reading X profile posts."):
                    return
                code_x, res_x = call_x_bridge(
                    "POST",
                    "/api/x/profile-posts",
                    body={
                        "handle": handle,
                        "limit": arg_int(body.get("limit"), 20, 1, 30, "limit"),
                        "manual_override": bool(body.get("manual_override", True)),
                        "override_window": bool(body.get("override_window", False)),
                    },
                    timeout=60.0,
                )
                self._send_json(HTTPStatus.OK if code_x == 200 else code_x, res_x)
                return

            if path == "/api/social/scout/pass-stale":
                raw_h = body.get("older_than_hours", 12)
                try:
                    hours = float(raw_h)
                except (TypeError, ValueError):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_hours", "message": "older_than_hours must be numeric."})
                    return
                if hours < 0 or hours > 720:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_hours", "message": "older_than_hours must be between 0 and 720."})
                    return
                res_ps = app.db.pass_stale_scout_items(older_than_hours=hours)
                self._send_json(HTTPStatus.OK, {"ok": True, **res_ps})
                return

            if path == "/api/social/scout/pass":
                item_id = str(body.get("id") or body.get("item_id") or "").strip()
                if not item_id:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "missing_id", "message": "id is required."})
                    return
                res_p = app.db.pass_scout_item(item_id)
                if not res_p:
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "not_found", "message": "Scout item not found."})
                    return
                self._send_json(HTTPStatus.OK, {"ok": True, **res_p})
                return

            if path == "/api/social/playbook/repeat-targets":
                raw_rt = body.get("repeat_targets")
                if not isinstance(raw_rt, list):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_repeat_targets", "message": "repeat_targets must be a list of handles."})
                    return
                saved_rt = app.db.set_repeat_targets(raw_rt)
                self._send_json(HTTPStatus.OK, {"ok": True, "repeat_targets": saved_rt})
                return

            if path.startswith("/api/social/"):
                parts = [seg for seg in path.split("/") if seg]
                # Expected: ['api', 'social', '<item_id>', '<action>']
                if len(parts) == 4:
                    item_id, action = parts[2], parts[3]
                    item = app.db.get_social_item(item_id)
                    if not item:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found", "message": "Social item not found."})
                        return
                    if action == "save-reply":
                        is_bridge = getattr(self, "_via_bridge", False)
                        if is_bridge and self._halt_blocked("SOCIAL_EDIT_BLOCKED", item_id, "HALT is active. Release HALT before editing drafts."):
                            return
                        locked_statuses = {"QUEUED", "SHAKER_QUEUED", "APPROVED", "SHIPPED", "POSTED", "ARCHIVED"}
                        cur_status = str(item.get("status") or "").upper()
                        if is_bridge and cur_status in locked_statuses:
                            self._send_json(
                                HTTPStatus.CONFLICT,
                                {"ok": False, "error": "item_locked", "message": f"Cannot edit item in status {cur_status} via bridge."},
                            )
                            return
                        if cur_status in ("SHIPPED", "POSTED", "ARCHIVED"):
                            self._send_json(
                                HTTPStatus.CONFLICT,
                                {"ok": False, "error": "terminal_item", "message": f"Cannot edit terminal item ({cur_status})."},
                            )
                            return
                        new_reply = str(body.get("user_reply") if "user_reply" in body else item.get("user_reply") or "").strip()
                        from .db import _safe_media_path_value
                        raw_media = str(body.get("media_path") if "media_path" in body else item.get("media_path") or "").strip()
                        raw_cover = str(body.get("cover_path") if "cover_path" in body else item.get("cover_path") or "").strip()
                        if raw_media:
                            new_media = _safe_media_path_value(raw_media)
                            if not new_media:
                                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_media_path"})
                                return
                        else:
                            new_media = ""
                        if raw_cover:
                            new_cover = _safe_media_path_value(raw_cover)
                            if not new_cover:
                                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_media_path"})
                                return
                        else:
                            new_cover = ""
                        changed = (
                            new_reply != str(item.get("user_reply") or "").strip()
                            or new_media != str(item.get("media_path") or "").strip()
                            or new_cover != str(item.get("cover_path") or "").strip()
                        )
                        upd_fields: dict[str, Any] = {
                            "user_reply": new_reply,
                            "source_text": str(body.get("source_text") if "source_text" in body else item.get("source_text") or "").strip(),
                            "niche_tag": str(body.get("niche_tag") if "niche_tag" in body else item.get("niche_tag") or "").strip(),
                            "media_path": new_media,
                            "format_kind": str(body.get("format_kind") if "format_kind" in body else item.get("format_kind") or "post").strip(),
                            "article_title": str(body.get("article_title") if "article_title" in body else item.get("article_title") or "").strip(),
                            "cover_path": new_cover,
                            "status": "DRAFTING" if cur_status == "INBOX" else cur_status,
                        }
                        if not is_bridge:
                            upd_fields["final_text"] = new_reply if "user_reply" in body else str(item.get("final_text") or "")
                        if changed:
                            upd_fields["proofed_reply"] = ""
                            upd_fields["proof_preflight_json"] = "{}"
                            upd_fields["laya_verdict_json"] = "{}"
                            if cur_status in ("PROOFED", "APPROVED"):
                                upd_fields["status"] = "DRAFTING"
                        updated = app.db.update_social_item(item_id, upd_fields)
                        if updated is None:
                            self._send_json(HTTPStatus.CONFLICT, {"ok": False, "error": "terminal_item"})
                            return
                        pb_warn = {"ok": True, "warn_count": 0, "warnings": []}
                        if updated and (updated.get("platform") or "x") == "x":
                            try:
                                pb_warn = check_reply_playbook(
                                    str(updated.get("user_reply") or ""),
                                    target_handle=str(updated.get("author_handle") or ""),
                                )
                            except Exception:
                                pass
                        self._send_json(HTTPStatus.OK, {"ok": True, "item": updated, "playbook": pb_warn})
                        return
                    if action == "generate-slide":
                        cart = app.db.get_state("active_cartridge", "diffuser/qwen3-8b")
                        # Save latest editor text if supplied
                        if "user_reply" in body:
                            item = app.db.update_social_item(
                                item_id,
                                {"user_reply": str(body["user_reply"]).strip(), "final_text": str(body["user_reply"]).strip()},
                            ) or item
                        try:
                            sl_res = generate_branded_slide_for_post(
                                item,
                                custom_hint=str(body.get("hint") or "").strip(),
                                active_cartridge=cart,
                            )
                        except Exception as exc:
                            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "slide_failed", "message": str(exc)})
                            return
                        updated = app.db.update_social_item(item_id, {"media_path": sl_res["path"]})
                        app.db.log_audit("SOCIAL_GENERATE_SLIDE", item_id, f"Rendered {sl_res['filename']} ({sl_res['frame_type']})")
                        self._send_json(HTTPStatus.OK, {"ok": True, "item": updated, "slide": sl_res})
                        return
                    if action == "delta-draft":
                        cart = app.db.get_state("active_cartridge", "diffuser/qwen3-8b")
                        try:
                            draft_res = draft_delta_reply_with_cava(item, active_cartridge=cart)
                        except Exception as exc:
                            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "delta_failed", "message": str(exc)})
                            return
                        updated = app.db.update_social_item(
                            item_id,
                            {
                                "user_reply": item.get("user_reply") or draft_res["delta_reply"],
                                "proofed_reply": draft_res["delta_reply"],
                                "proof_notes": draft_res["proof_notes"],
                                "proof_preflight": draft_res["preflight"],
                                "laya_verdict": draft_res["laya"],
                                "final_text": draft_res["delta_reply"],
                                "status": "PROOFED",
                                "error_message": "",
                            },
                        )
                        app.db.log_audit("SOCIAL_DELTA_DRAFT", item_id, f"laya={draft_res['laya'].get('verdict')} ms={draft_res['latency_ms']}")
                        self._send_json(HTTPStatus.OK, {"ok": True, "item": updated, "draft": draft_res})
                        return
                    if action == "proof":
                        raw_reply = str(body.get("user_reply") if "user_reply" in body else item.get("user_reply") or "").strip()
                        if not raw_reply:
                            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "empty_reply", "message": "Write your reply first so Cava can proof it."})
                            return
                        cart = app.db.get_state("active_cartridge", "diffuser/qwen3-8b")
                        try:
                            proof = proof_reply_with_cava(item, raw_reply, active_cartridge=cart)
                        except Exception as exc:
                            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "proof_failed", "message": str(exc)})
                            return
                        updated = app.db.update_social_item(
                            item_id,
                            {
                                "user_reply": raw_reply,
                                "proofed_reply": proof["proofed_reply"],
                                "proof_notes": proof["proof_notes"],
                                "proof_preflight": proof["preflight"],
                                "laya_verdict": proof["laya"],
                                "final_text": proof["proofed_reply"],
                                "status": "PROOFED",
                                "error_message": "",
                            },
                        )
                        app.db.log_audit("SOCIAL_PROOFED", item_id, f"backend={proof['backend']} laya={proof['laya'].get('verdict')}")
                        self._send_json(HTTPStatus.OK, {"ok": True, "item": updated, "proof": proof})
                        return
                    if action == "accept":
                        halted, halt_reason, _ = app.db.is_halted()
                        mode = str(body.get("mode") or "queue").strip().lower()
                        final_text = str(body.get("final_text") or item.get("final_text") or item.get("proofed_reply") or item.get("user_reply") or "").strip()
                        if not final_text:
                            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "empty_text", "message": "Final text cannot be empty."})
                            return
                        attachments = [{"name": Path(item["media_path"]).name, "aspect": "16:9"}] if item.get("media_path") else []
                        pf_plat = "x_long" if ((item.get("platform") or "x") == "x" and item.get("kind") in ("studio", "new_post")) else (item.get("platform") or "x")
                        pf = run_preflight(platform=pf_plat, text=final_text, attachments=attachments, context_type="general")
                        if not pf["passed"] and mode in ("queue", "now"):
                            self._send_json(
                                HTTPStatus.CONFLICT,
                                {"error": "preflight_failed", "message": "Fix preflight blockers before queueing in Shaker.", "preflight": pf},
                            )
                            return
                        if mode == "save":
                            updated = app.db.update_social_item(
                                item_id,
                                {
                                    "final_text": final_text,
                                    "proof_preflight": pf,
                                    "status": "SAVED",
                                    "scheduled_at_utc": "",
                                    "scheduled_delta_secs": 0,
                                    "error_message": "",
                                },
                            )
                            app.db.log_audit("SOCIAL_SAVED", item_id, "Saved in Social queue without shipping")
                            self._send_json(HTTPStatus.OK, {"ok": True, "item": updated, "counts": app.db.count_social_badges()})
                            return
                        if halted:
                            app.db.log_audit("SOCIAL_ACCEPT_BLOCKED", item_id, "blocked: halt_active")
                            self._send_json(HTTPStatus.LOCKED, {"ok": False, "error": "halt_active", "message": f"HALT engaged: {halt_reason or 'Release Halt first.'}"})
                            return
                        if not body.get("allow_duplicate"):
                            dup = app.db.find_already_posted_match(final_text)
                            if dup:
                                self._send_json(
                                    HTTPStatus.CONFLICT,
                                    {
                                        "error": "already_posted",
                                        "message": f"Blocked duplicate! Already live on @operator ({dup.get('posted_at','')[:10]}): {dup.get('url','')}",
                                        "match": dup,
                                    },
                                )
                                return
                        app.db.update_social_item(item_id, {"proof_preflight": pf})
                        if mode == "now":
                            offset_s = arg_int(body.get("offset_secs"), 4, 0, 3600, "offset_secs")
                            updated = app.db.queue_social_item_now(item_id, final_text, offset_secs=offset_s)
                        else:
                            updated = app.db.queue_social_item_in_shaker(item_id, final_text)
                        self._send_json(HTTPStatus.OK, {"ok": True, "item": updated, "counts": app.db.count_social_badges()})
                        return
                    if action == "hold":
                        updated = app.db.update_social_item(
                            item_id,
                            {"status": "SAVED", "scheduled_at_utc": "", "scheduled_delta_secs": 0},
                        )
                        app.db.log_audit("SOCIAL_HOLD", item_id, "Pulled back from Shaker to SAVED")
                        self._send_json(HTTPStatus.OK, {"ok": True, "item": updated, "counts": app.db.count_social_badges()})
                        return
                    if action == "archive":
                        updated = app.db.update_social_item(
                            item_id,
                            {"status": "ARCHIVED", "scheduled_at_utc": "", "scheduled_delta_secs": 0},
                        )
                        self._send_json(HTTPStatus.OK, {"ok": True, "item": updated, "counts": app.db.count_social_badges()})
                        return

            if path.startswith("/api/nod/approvals/"):
                parts = [seg for seg in path.split("/") if seg]
                if len(parts) == 5 and parts[0] == "api" and parts[1] == "nod" and parts[2] == "approvals" and parts[4] in ("approve", "reject"):
                    approval_id = parts[3]
                    action = parts[4]
                    if self._halt_blocked(
                        "NOD_APPROVAL_BLOCKED",
                        approval_id,
                        "HALT is active. Release HALT before acting on Nod approvals.",
                    ):
                        return
                    st_a, data_a = decide_nod_approval(
                        approval_id=approval_id,
                        approved=(action == "approve"),
                        message_id=str(body.get("message_id") or body.get("replyToMessageId") or ""),
                        thread_id=str(body.get("thread_id") or body.get("threadId") or ""),
                        bot_id=body.get("bot_id") or body.get("botId"),
                        text=str(body.get("text") or ""),
                    )
                    app.db.log_audit(
                        "NOD_APPROVAL_APPROVE" if action == "approve" else "NOD_APPROVAL_REJECT",
                        approval_id[:60],
                        f"HTTP {st_a}",
                    )
                    self._send_json(st_a, data_a)
                    return

            if path == "/api/studio/evidence-snippet":
                st_ev, res_ev = app.evidence_composer.build_snippet(body)
                self._send_json(st_ev, res_ev)
                return

            if path in ("/api/fleet/power/wake", "/api/power/wake"):
                if self._halt_blocked("FLEET_POWER_HALTED", "wake", "HALT is active. Release HALT before waking fleet nodes."):
                    return
                idem_hdr = (self.headers.get("Idempotency-Key") or body.get("idempotency_key") or "").strip()
                st_w, res_w = app.power_hub.wake(
                    node=str(body.get("node") or ""),
                    reason=str(body.get("reason") or ""),
                    lease_mins=body.get("lease_mins"),
                    wait=bool(body.get("wait", False)),
                    idempotency_key=idem_hdr,
                )
                self._send_json(st_w, res_w)
                return

            if path in ("/api/fleet/power/wake-for-job", "/api/power/wake-for-job"):
                if self._halt_blocked("FLEET_POWER_HALTED", "wake-for-job", "HALT is active. Release HALT before waking fleet nodes."):
                    return
                idem_hdr = (self.headers.get("Idempotency-Key") or body.get("idempotency_key") or "").strip()
                st_w, res_w = app.power_hub.wake_for_job(
                    capability=str(body.get("capability") or ""),
                    vram_gb=body.get("vram_gb"),
                    reason=str(body.get("reason") or ""),
                    idempotency_key=idem_hdr,
                )
                self._send_json(st_w, res_w)
                return

            if path in ("/api/fleet/power/lease", "/api/power/lease"):
                if self._halt_blocked("FLEET_POWER_HALTED", "lease", "HALT is active. Release HALT before setting power leases."):
                    return
                idem_hdr = (self.headers.get("Idempotency-Key") or body.get("idempotency_key") or "").strip()
                st_l, res_l = app.power_hub.lease(
                    node=str(body.get("node") or ""),
                    mins=body.get("mins") if body.get("mins") is not None else body.get("duration_mins"),
                    reason=str(body.get("reason") or ""),
                    idempotency_key=idem_hdr,
                )
                self._send_json(st_l, res_l)
                return

            if path in ("/api/fleet/power/unpin", "/api/power/unpin"):
                if self._halt_blocked("FLEET_POWER_HALTED", "unpin", "HALT is active. Release HALT before releasing power leases."):
                    return
                idem_hdr = (self.headers.get("Idempotency-Key") or body.get("idempotency_key") or "").strip()
                st_u, res_u = app.power_hub.unpin(
                    node=str(body.get("node") or ""),
                    reason=str(body.get("reason") or ""),
                    idempotency_key=idem_hdr,
                )
                self._send_json(st_u, res_u)
                return

            if path in ("/api/fleet/power/sleep", "/api/power/sleep"):
                if self._halt_blocked("FLEET_POWER_HALTED", "sleep", "HALT is active. Release HALT before sleeping fleet nodes."):
                    return
                idem_hdr = (self.headers.get("Idempotency-Key") or body.get("idempotency_key") or "").strip()
                st_s, res_s = app.power_hub.sleep(
                    node=str(body.get("node") or ""),
                    reason=str(body.get("reason") or ""),
                    idempotency_key=idem_hdr,
                )
                self._send_json(st_s, res_s)
                return

            if path.startswith("/api/fleet/receipts/"):
                parts = [seg for seg in path.split("/") if seg]
                if len(parts) == 5 and parts[4] == "check":
                    st_chk, res_chk = app.cli_agents.check_fleet_receipt(parts[3])
                    self._send_json(st_chk, res_chk)
                    return

            if path == "/api/cli-agents/dispatch":
                if self._halt_blocked("CLI_AGENT_HALTED", "dispatch", "HALT is active. Release HALT before dispatching CLI agents."):
                    return
                st_d, res_d = app.cli_agents.dispatch(body)
                self._send_json(st_d, res_d)
                return

            if path == "/api/cli-agents/council":
                if self._halt_blocked("CLI_COUNCIL_HALTED", "council", "HALT is active. Release HALT before launching a blinded council."):
                    return
                st_co, res_co = app.cli_agents.dispatch_council(body)
                self._send_json(st_co, res_co)
                return

            if path.startswith("/api/cli-agents/runs/"):
                parts = [seg for seg in path.split("/") if seg]
                if len(parts) == 5 and parts[4] == "cancel":
                    if self._halt_blocked("CLI_AGENT_HALTED", parts[3], "HALT is active. Release HALT before cancelling CLI runs."):
                        return
                    st_c, res_c = app.cli_agents.cancel_run(parts[3])
                    self._send_json(st_c, res_c)
                    return

            if path.startswith("/api/cli-agents/councils/"):
                parts = [seg for seg in path.split("/") if seg]
                if len(parts) == 5 and parts[4] == "cancel":
                    if self._halt_blocked("CLI_COUNCIL_HALTED", parts[3], "HALT is active. Release HALT before cancelling a council."):
                        return
                    st_cc, res_cc = app.cli_agents.cancel_council(parts[3])
                    self._send_json(st_cc, res_cc)
                    return

            if path == "/api/automations/runbooks":
                if self._halt_blocked("AUTOMATION_HALTED", "runbooks", "HALT is active. Release HALT before editing runbooks."):
                    return
                st_r, res_r = app.automations.upsert_runbook(body)
                self._send_json(st_r, res_r)
                return

            if path.startswith("/api/automations/runbooks/"):
                parts = [seg for seg in path.split("/") if seg]
                if len(parts) == 5 and parts[4] == "simulate":
                    st_sim, res_sim = app.automations.simulate_runbook(parts[3], body)
                    self._send_json(st_sim, res_sim)
                    return

            if path == "/api/automations/pulse":
                if self._halt_blocked("AUTOMATION_HALTED", "pulse", "HALT is active. Release HALT before running automation pulses."):
                    return
                st_p, res_p = app.automations.run_pulse(
                    runbook_id=(str(body.get("runbook_id") or "").strip() or None),
                    dry_run=bool(body.get("dry_run", True)),
                    max_items=arg_int(body.get("max_items"), 5, 1, 20, "max_items"),
                )
                self._send_json(st_p, res_p)
                return

            if path == "/api/automations/investigate":
                if self._halt_blocked("AUTOMATION_HALTED", "investigate", "HALT is active. Release HALT before running investigations."):
                    return
                st_i, res_i = app.automations.investigate(body)
                self._send_json(st_i, res_i)
                return

            if path.startswith("/api/automations/cases/"):
                parts = [seg for seg in path.split("/") if seg]
                if len(parts) == 5 and parts[4] in ("reverify", "stage", "approve"):
                    case_id = parts[3]
                    action = parts[4]
                    if self._halt_blocked("AUTOMATION_HALTED", case_id, "HALT is active. Release HALT before modifying dossiers."):
                        return
                    if action == "reverify":
                        st_c, res_c = app.automations.reverify_case(case_id)
                    elif action == "stage":
                        draft_arg = body["draft_text"] if "draft_text" in body else None
                        st_c, res_c = app.automations.stage_case(case_id, draft_text=draft_arg)
                    else:
                        if getattr(self, "_via_bridge", False):
                            self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "operator_pin_required"})
                            return
                        final_arg = body["final_text"] if "final_text" in body else None
                        st_c, res_c = app.automations.approve_case(
                            case_id,
                            approval_digest=str(body.get("approval_digest") or ""),
                            final_text=final_arg,
                            dispatch_live=bool(body.get("dispatch_live", False)),
                        )
                    self._send_json(st_c, res_c)
                    return

            if path == "/api/automations/rules/distill":
                if self._halt_blocked("AUTOMATION_HALTED", "distill", "HALT is active. Release HALT before distilling rules."):
                    return
                st_d, res_d = app.automations.distill_rule(body)
                self._send_json(st_d, res_d)
                return

            if path.startswith("/api/automations/rules/"):
                parts = [seg for seg in path.split("/") if seg]
                if len(parts) == 5 and parts[4] in ("replay", "status"):
                    rule_id = parts[3]
                    action = parts[4]
                    if self._halt_blocked("AUTOMATION_HALTED", rule_id, "HALT is active. Release HALT before modifying rules."):
                        return
                    if action == "replay":
                        st_rl, res_rl = app.automations.replay_rule(rule_id)
                    else:
                        if getattr(self, "_via_bridge", False):
                            self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "operator_pin_required"})
                            return
                        st_rl, res_rl = app.automations.set_rule_status(rule_id, str(body.get("status") or ""))
                    self._send_json(st_rl, res_rl)
                    return

            if path.startswith("/api/nod/"):
                nod_path = safe_nod_path(path)
                if nod_path is None:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_path"})
                    return
                if self._halt_blocked("NOD_POST_BLOCKED", nod_path, "HALT is active. Release HALT before starting Nod work."):
                    return
                st_n, data_n = nod_api("POST", nod_path, body=body, timeout=20.0)
                app.db.log_audit("NOD_POST", nod_path, f"HTTP {st_n}")
                self._send_json(st_n, data_n)
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})

    return MFDHandler


def parse_bind(bind_str: str) -> tuple[str, int]:
    if ":" not in bind_str:
        return "127.0.0.1", int(bind_str)
    host, port_s = bind_str.rsplit(":", 1)
    return host or "127.0.0.1", int(port_s)


def main() -> int:
    parser = argparse.ArgumentParser(description="Cavalier MFD Server")
    parser.add_argument("--bind", default="127.0.0.1:5845", help="Loopback bind host:port")
    parser.add_argument("--db", default=str(DEFAULT_DB_PATH), help="SQLite DB path")
    parser.add_argument("--pin-file", default=str(DEFAULT_PIN_JSON), help="PIN hash JSON path")
    parser.add_argument("--pin-ref", default=str(DEFAULT_PIN_REF), help="Operator PIN reference path")
    args = parser.parse_args()

    host, port = parse_bind(args.bind)
    if host not in ("127.0.0.1", "localhost", "::1"):
        sys.stderr.write("Refusing non-loopback bind; Cavalier MFD must bind to loopback only.\n")
        return 2

    app = CavalierApp(
        db_path=Path(args.db),
        pin_json_path=Path(args.pin_file),
        pin_ref_path=Path(args.pin_ref),
        static_dir=STATIC_DIR,
    )
    disable_workers = os.environ.get("CAVALIER_DISABLE_BACKGROUND_WORKERS", "").strip().lower() in ("1", "true", "yes", "on")
    shaker_worker = ShakerWorker(app.db) if not disable_workers else None
    if shaker_worker is not None:
        shaker_worker.start()
    auto_worker = AutomationLoopWorker(app.automations, app.db)
    auto_worker.start()
    server = ThreadingHTTPServer((host, port), make_handler(app))
    server.daemon_threads = True

    def _shutdown(signum: int, _frame: Any) -> None:
        sys.stderr.write(f"[cavalier-mfd] signal {signum}, shutting down...\n")
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    sys.stderr.write(f"[cavalier-mfd] listening on http://{host}:{port}\n")
    try:
        server.serve_forever()
    finally:
        auto_worker.stop()
        if shaker_worker is not None:
            shaker_worker.stop()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
