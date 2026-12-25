"""SQLite persistence layer for Cavalier MFD."""

from __future__ import annotations

import json
import os
import re
import secrets
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# Redact the operator's personal name without storing that literal in source.
_PRIVATE_NAME = "".join(chr(c) for c in (83, 99, 111, 116, 116))
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_DASH_RE = re.compile("[\u2013\u2014]")

OPP_CATEGORIES = ("challenge", "giveaway", "grant", "watch")
OPP_TRACKS = ("personal", "public_persona")
OPP_STATUSES = ("new", "watching", "needs_account", "ready", "entered", "won", "passed")
OPP_BRIDGE_STATUSES = ("new", "watching")
OPP_PROTECTED_STATUSES = ("entered", "won", "passed")

# Real prospects from the hardware-hunt shortlist. Research tracking only.
# Nothing here enters a giveaway or stores a personal name or email address.
DEFAULT_OPPORTUNITIES: tuple[dict[str, Any], ...] = (
    {
        "slug": "amd-lemonade-challenge",
        "title": "AMD Lemonade Developer Challenge",
        "category": "challenge",
        "rank": 1,
        "prize": "Strix Halo laptop (while supplies last)",
        "deadline_nst": "Open while supplies last",
        "eligibility": "Individual, Canada/NL (re-confirm challenge terms before submit)",
        "official_url": "https://www.amd.com/en/developer/resources/technical-articles/2026/join-the-lemonade-developer-challenge.html",
        "rules_url": "",
        "rules_verified": 1,
        "identity_track": "personal",
        "status": "needs_account",
        "blocker": "Needs AMD AI Developer Program account (blocked Akamai 403 on NUC) and completed custom reranker",
        "next_step": "Create AMD account in browser, run Lemonade NPU eval with Thaladex, record short demo",
        "niche_fit": "Best fit: open-source Rust NPU-first memory engine benchmark on AMD NPU",
    },
    {
        "slug": "amd-ai-dev-sweepstakes",
        "title": "AMD AI Developer Program Monthly Sweepstakes",
        "category": "giveaway",
        "rank": 2,
        "prize": "HP Omnibook Ultra 14 (Ryzen AI 9 365) + Radeon RX 9070 XT",
        "deadline_nst": "25 Dec 2026, 2:30 AM NST",
        "eligibility": "18+, US and Canada (NL eligible, skill-testing question)",
        "official_url": "https://www.amd.com/en/developer/ai-dev-program.html",
        "rules_url": "https://www.amd.com/en/developer/ai-dev-program.html#faqs",
        "rules_verified": 1,
        "identity_track": "personal",
        "status": "needs_account",
        "blocker": "Same AMD account signup needed in browser (Akamai 403 on NUC)",
        "next_step": "Create AMD AI Developer Program account; membership auto-enters monthly draw",
        "niche_fit": "Strong practical fit: Ryzen AI NPU laptop plus discrete GPU for fleet",
    },
    {
        "slug": "lenovo-legion-tower-5",
        "title": "Lenovo Legion Tower 5 Monthly Giveaway",
        "category": "giveaway",
        "rank": 3,
        "prize": "Lenovo Legion Tower 5 (Gleam LQSqO; confirm final specs in rules)",
        "deadline_nst": "5 Jan 2027, 1:29 AM NST",
        "eligibility": "US and Canada (NL eligible, skill-testing question)",
        "official_url": "https://www.lenovo.com/creator/monthly-giveaway-2",
        "rules_url": "",
        "rules_verified": 0,
        "identity_track": "personal",
        "status": "needs_account",
        "blocker": "Lenovo ID signup hung on au/en locale; register Lenovo ID directly in browser",
        "next_step": "Register Lenovo ID, submit basic Gleam entry; skip public social entries unless approved",
        "niche_fit": "Strong CUDA/Blender tower upgrade; basic entry only",
    },
    {
        "slug": "asus-rog-christmas-doors",
        "title": "ASUS ROG Christmas Advent Doors",
        "category": "giveaway",
        "rank": 4,
        "prize": "24 daily hardware doors through late Dec (hardware days only)",
        "deadline_nst": "Daily doors through 24 Dec 2026",
        "eligibility": "Unconfirmed (official calendar URLs 404; check official rules before entry)",
        "official_url": "https://rog.asus.com/rog-christmas-giveaway-2026/",
        "rules_url": "",
        "rules_verified": 0,
        "identity_track": "personal",
        "status": "watching",
        "blocker": "Official ASUS URLs returned 404; aggregator listings only so far",
        "next_step": "Check daily in morning hunt for hardware door with readable official rules",
        "niche_fit": "Worth entering only on real laptop/GPU doors once rules load",
    },
    {
        "slug": "ciq-2027-spark-watch",
        "title": "CIQ 2027 Spark Giveaways",
        "category": "watch",
        "rank": 5,
        "prize": "DGX Spark / GB10 class hardware watch",
        "deadline_nst": "2027 watch (not yet open)",
        "eligibility": "To verify once official page opens (Canada/NL individual)",
        "official_url": "",
        "rules_url": "",
        "rules_verified": 0,
        "identity_track": "personal",
        "status": "watching",
        "blocker": "Official URL not yet published",
        "next_step": "Watch monthly for official CIQ 2027 announcement",
        "niche_fit": "Closest direct match to DGX Spark hardware target",
    },
)


_PRIVATE_HOST_SUFFIXES = (".local", ".lan", ".internal", ".home", ".localdomain", ".localhost", ".arpa")


def public_https_url(raw: Any, limit: int = 500) -> str:
    """v47 audit: return the URL only when it is a public https:// link, else "".

    Rejects javascript:, data:, file: and every non-https scheme, embedded credentials,
    control characters, loopback / private / link-local / reserved IP literals (v4 and v6,
    including decimal and hex encodings), localhost and LAN-only host suffixes.
    """
    import ipaddress
    import urllib.parse as _up

    url = str(raw or "").strip()
    if not url or len(url) > limit:
        return ""
    if any(ord(ch) < 0x21 or ord(ch) == 0x7F for ch in url) or "\\" in url:
        return ""
    try:
        parts = _up.urlsplit(url)
    except ValueError:
        return ""
    if parts.scheme.lower() != "https" or not url.lower().startswith("https://"):
        return ""
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        return ""
    try:
        host = (parts.hostname or "").strip().lower().rstrip(".")
        _ = parts.port
    except ValueError:
        return ""
    if not host or host == "localhost" or host.endswith(_PRIVATE_HOST_SUFFIXES) or "." not in host and ":" not in host:
        return ""
    candidates = [host]
    if re.fullmatch(r"(?:0x[0-9a-f]+|\d+)", host):
        try:
            candidates.append(str(ipaddress.ip_address(int(host, 0))))
        except ValueError:
            return ""
    for cand in candidates:
        try:
            ip = ipaddress.ip_address(cand)
        except ValueError:
            if re.fullmatch(r"[0-9.]+", cand):
                return ""  # odd dotted forms like 127.1 or 10.0.1
            continue
        if not ip.is_global or ip.is_multicast:
            return ""
    return url


def strip_dashes(text: str) -> str:
    return _DASH_RE.sub("-", str(text or ""))


LAYA_LABELS = ("builder_signal", "casual_chatter", "spam_or_hype")


_ALLOWED_SOCIAL_MEDIA_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".mp4", ".mov", ".webm"})
_SAFE_SOCIAL_MEDIA_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_API_MEDIA_PREFIX = "/api/social/media/"


def _safe_media_path_value(raw: Any) -> str:
    """Normalize media_path/cover_path to a strict basename-only string.

    Accepts bare safe basenames, '/api/social/media/<safe_basename>', or an exact
    match directly inside CAVALIER_MEDIA_DIR (stripped to basename). Rejects any
    other slash, backslash, '..', NUL, leading dot, or disallowed extension.
    """
    val = str(raw or "").strip()
    if not val:
        return ""
    if "\x00" in val or "\\" in val or ".." in val:
        return ""
    candidate = val
    if val.startswith(_API_MEDIA_PREFIX):
        candidate = val[len(_API_MEDIA_PREFIX):]
    elif "/" in val:
        # Allow legacy absolute path ONLY if its direct parent equals CAVALIER_MEDIA_DIR.
        mdir_raw = os.environ.get("CAVALIER_MEDIA_DIR", "").strip()
        if not mdir_raw:
            return ""
        try:
            p = Path(val)
            mdir = Path(mdir_raw).expanduser().resolve()
            if p.parent.resolve() != mdir:
                return ""
            candidate = p.name
        except OSError:
            return ""
    if not candidate or "/" in candidate or "\\" in candidate or ".." in candidate:
        return ""
    if not _SAFE_SOCIAL_MEDIA_NAME_RE.match(candidate):
        return ""
    if Path(candidate).suffix.lower() not in _ALLOWED_SOCIAL_MEDIA_EXTS:
        return ""
    return candidate


def _laya_label(raw: Any) -> str:
    val = str(raw or "").strip()
    return val if val in LAYA_LABELS else ""


def _safe_int(raw: Any, default: int, lo: int, hi: int) -> int:
    try:
        val = int(float(raw)) if raw not in (None, "") else default
    except (TypeError, ValueError, OverflowError):
        val = default
    return max(lo, min(hi, val))


def redact_private(text: str) -> str:
    """Drop personal name and email addresses from any string we store or return."""
    cleaned = strip_dashes(text)
    cleaned = _EMAIL_RE.sub("", cleaned)
    return re.sub(rf"\b{re.escape(_PRIVATE_NAME)}\b", "the operator", cleaned, flags=re.IGNORECASE)


SAMPLE_COMMS = [
    {
        "id": "CM-101",
        "is_sample": 1,
        "platform": "x",
        "source_type": "mention",
        "author_handle": "@homelab_dev",
        "source_ref": "X Mention / Diffuser Fleet",
        "source_title": "Question on multi-GPU VRAM scheduling in Diffuser",
        "source_body": "@operator How are you avoiding OOM collisions when mixing a local 12 GB RTX 3060 with cloud Colab Blackwell jobs in Diffuser? Static config or live polling?",
        "draft_text": "Diffuser checks live nvidia-smi VRAM telemetry alongside accounting slots before routing any job. Local cards run one-card-one-service isolation, while heavier video renders burst cleanly to Colab Blackwell without colliding with local chat or voice.",
        "attachments": [{"name": "charts/diffuser-fleet-16x9.png", "aspect": "16:9"}],
        "context_type": "general",
        "provenance_tags": ["diffuser", "brand_rules", "approval_tiers"],
    },
    {
        "id": "CM-102",
        "is_sample": 1,
        "platform": "github",
        "source_type": "issue",
        "author_handle": "kestrel-ops",
        "source_ref": "Operator/Diffuser#42",
        "source_title": "OpenAI gateway tool_calls support for local agent harnesses",
        "source_body": "Feature check: does the Diffuser OpenAI-compatible gateway pass through `tools` and `tool_choice` to the local Qwen3 worker so agent harnesses like Nod can invoke MCP tools?",
        "draft_text": "Yes. The Diffuser OpenAI gateway passes `tools`, `tool_choice`, and structured `tool_calls` through on `/v1/chat/completions`, and tags each model in `/v1/models` with its cartridge tier so harnesses know when operator approval is required.",
        "attachments": [],
        "context_type": "general",
        "provenance_tags": ["diffuser", "streamline", "approval_tiers"],
    },
    {
        "id": "CM-103",
        "is_sample": 1,
        "platform": "x",
        "source_type": "reply",
        "author_handle": "@gpu_tinkerer",
        "source_ref": "X Reply / Benchmark Win (Brand Check Required)",
        "source_title": "Needs brand preflight cleanup before staging",
        "source_body": "Saw your latest fleet benchmark numbers on the RTX 3060 + RTX 2070 rig. Wild throughput for a home rack!",
        "draft_text": "Appreciate it! Diffuser crushed our latest thermal and throughput win \u2014 steady clocks across both cards with zero throttling.",
        "attachments": [{"name": "art/bug.png", "aspect": "16:9"}],
        "context_type": "win",
        "provenance_tags": ["brand_rules", "diffuser", "approval_tiers"],
    },
    {
        "id": "CM-104",
        "is_sample": 1,
        "platform": "youtube",
        "source_type": "comment",
        "author_handle": "@dad_jokes_daily",
        "source_ref": "YouTube: With Mr. Dad: Code Brown (Ep. 1)",
        "source_title": "Audience comment on With Mr. Dad: Code Brown",
        "source_body": "The hallway sprint scene in Code Brown had me crying laughing. When is Episode 2 dropping, and how are you keeping the character voices so consistent?",
        "draft_text": "Glad that hallway scene landed! Episode 2 is in active storyboarding now. We lock reference keyframes and keep dedicated voice profiles per character so every shot sounds like the same cast.",
        "attachments": [],
        "context_type": "general",
        "provenance_tags": ["youtube", "brand_rules", "approval_tiers"],
    },
]


class CavalierDB:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()
        try:
            os.chmod(self.db_path, 0o600)
        except OSError:
            pass

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS system_state (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS comms_items (
                        id TEXT PRIMARY KEY,
                        is_sample INTEGER NOT NULL DEFAULT 0,
                        platform TEXT NOT NULL,
                        source_type TEXT NOT NULL,
                        author_handle TEXT NOT NULL,
                        source_ref TEXT NOT NULL,
                        source_title TEXT NOT NULL,
                        source_body TEXT NOT NULL,
                        draft_text TEXT NOT NULL,
                        attachments_json TEXT NOT NULL DEFAULT '[]',
                        context_type TEXT NOT NULL DEFAULT 'general',
                        status TEXT NOT NULL DEFAULT 'PENDING',
                        provenance_tags_json TEXT NOT NULL DEFAULT '[]',
                        approval_receipt_json TEXT,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS dispatch_queue (
                        id TEXT PRIMARY KEY,
                        source_comms_id TEXT,
                        platform TEXT NOT NULL,
                        target_ref TEXT NOT NULL,
                        body TEXT NOT NULL,
                        attachments_json TEXT NOT NULL DEFAULT '[]',
                        context_type TEXT NOT NULL DEFAULT 'general',
                        schedule_mode TEXT NOT NULL DEFAULT 'STAGE_DRY_RUN',
                        scheduled_for TEXT,
                        status TEXT NOT NULL DEFAULT 'STAGED_DRY_RUN',
                        cartridge_id TEXT NOT NULL DEFAULT 'diffuser/qwen3-8b',
                        receipt_id TEXT NOT NULL,
                        preflight_json TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS chat_messages (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        role TEXT NOT NULL,
                        content TEXT NOT NULL,
                        backend TEXT NOT NULL DEFAULT '',
                        model TEXT NOT NULL DEFAULT '',
                        latency_ms INTEGER,
                        created_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS audit_log (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        ts TEXT NOT NULL,
                        action TEXT NOT NULL,
                        target_id TEXT,
                        detail TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS x_live_posts (
                        url TEXT PRIMARY KEY,
                        posted_at TEXT NOT NULL DEFAULT '',
                        text TEXT NOT NULL DEFAULT '',
                        synced_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS social_items (
                        id TEXT PRIMARY KEY,
                        platform TEXT NOT NULL DEFAULT 'x',
                        kind TEXT NOT NULL DEFAULT 'comment',
                        external_id TEXT UNIQUE,
                        author_handle TEXT NOT NULL DEFAULT '',
                        author_name TEXT NOT NULL DEFAULT '',
                        source_text TEXT NOT NULL DEFAULT '',
                        source_url TEXT NOT NULL DEFAULT '',
                        parent_url TEXT NOT NULL DEFAULT '',
                        source_created_at TEXT NOT NULL DEFAULT '',
                        user_reply TEXT NOT NULL DEFAULT '',
                        proofed_reply TEXT NOT NULL DEFAULT '',
                        proof_notes_json TEXT NOT NULL DEFAULT '[]',
                        proof_preflight_json TEXT NOT NULL DEFAULT '{}',
                        laya_verdict_json TEXT NOT NULL DEFAULT '{}',
                        final_text TEXT NOT NULL DEFAULT '',
                        media_path TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL DEFAULT 'INBOX',
                        scheduled_at_utc TEXT NOT NULL DEFAULT '',
                        scheduled_delta_secs INTEGER NOT NULL DEFAULT 0,
                        shipped_at_utc TEXT NOT NULL DEFAULT '',
                        live_url TEXT NOT NULL DEFAULT '',
                        proof_screenshot TEXT NOT NULL DEFAULT '',
                        error_message TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS opportunities (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        slug TEXT UNIQUE NOT NULL,
                        title TEXT NOT NULL,
                        category TEXT NOT NULL DEFAULT 'giveaway',
                        rank INTEGER NOT NULL DEFAULT 50,
                        prize TEXT NOT NULL DEFAULT '',
                        deadline_nst TEXT NOT NULL DEFAULT '',
                        eligibility TEXT NOT NULL DEFAULT '',
                        official_url TEXT NOT NULL DEFAULT '',
                        rules_url TEXT NOT NULL DEFAULT '',
                        rules_verified INTEGER NOT NULL DEFAULT 0,
                        identity_track TEXT NOT NULL DEFAULT 'personal',
                        status TEXT NOT NULL DEFAULT 'new',
                        blocker TEXT NOT NULL DEFAULT '',
                        next_step TEXT NOT NULL DEFAULT '',
                        niche_fit TEXT NOT NULL DEFAULT '',
                        notes TEXT NOT NULL DEFAULT '',
                        source_query TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS daily_goals (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        title TEXT NOT NULL,
                        project_id TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL DEFAULT 'open',
                        date_nst TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS project_priorities (
                        project_id TEXT PRIMARY KEY,
                        lane TEXT NOT NULL DEFAULT 'watching',
                        priority TEXT NOT NULL DEFAULT 'P2',
                        owner_lane TEXT NOT NULL DEFAULT 'agy',
                        blocker TEXT NOT NULL DEFAULT '',
                        notes TEXT NOT NULL DEFAULT '',
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS automation_runbooks (
                        id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        surface TEXT NOT NULL DEFAULT 'github',
                        enabled INTEGER NOT NULL DEFAULT 1,
                        cadence_mins INTEGER NOT NULL DEFAULT 60,
                        config_json TEXT NOT NULL DEFAULT '{}',
                        last_pulse_at TEXT NOT NULL DEFAULT '',
                        last_outcome TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS automation_pulses (
                        id TEXT PRIMARY KEY,
                        runbook_id TEXT NOT NULL,
                        dedupe_key TEXT UNIQUE NOT NULL,
                        outcome TEXT NOT NULL,
                        reason TEXT NOT NULL DEFAULT '',
                        source_url TEXT NOT NULL DEFAULT '',
                        case_id TEXT NOT NULL DEFAULT '',
                        meta_json TEXT NOT NULL DEFAULT '{}',
                        created_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_auto_pulses_runbook_ts
                        ON automation_pulses(runbook_id, created_at DESC);

                    CREATE TABLE IF NOT EXISTS investigation_cases (
                        id TEXT PRIMARY KEY,
                        target_kind TEXT NOT NULL,
                        target_url TEXT NOT NULL DEFAULT '',
                        repo TEXT NOT NULL DEFAULT '',
                        number INTEGER,
                        source_updated_at TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL DEFAULT 'OPEN',
                        verdict TEXT NOT NULL DEFAULT '',
                        challenge_json TEXT NOT NULL DEFAULT '{}',
                        council_json TEXT NOT NULL DEFAULT '{}',
                        tool_trace_json TEXT NOT NULL DEFAULT '[]',
                        draft_text TEXT NOT NULL DEFAULT '',
                        preflight_json TEXT NOT NULL DEFAULT '{}',
                        approval_digest TEXT NOT NULL DEFAULT '',
                        evidence_diff_json TEXT NOT NULL DEFAULT '{}',
                        budget_json TEXT NOT NULL DEFAULT '{}',
                        runbook_id TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_inv_cases_status_ts
                        ON investigation_cases(status, updated_at DESC);

                    CREATE TABLE IF NOT EXISTS learned_rules (
                        id TEXT PRIMARY KEY,
                        title TEXT NOT NULL,
                        scope TEXT NOT NULL DEFAULT 'all',
                        trigger_pattern TEXT NOT NULL DEFAULT '',
                        action_bias TEXT NOT NULL DEFAULT 'NO_REPLY_STAY_SILENT',
                        rule_text TEXT NOT NULL DEFAULT '',
                        source_case_id TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL DEFAULT 'PROPOSED',
                        replay_report_json TEXT NOT NULL DEFAULT '{}',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS cli_agent_runs (
                        id TEXT PRIMARY KEY,
                        agent_id TEXT NOT NULL,
                        workspace_slug TEXT NOT NULL DEFAULT '',
                        profile TEXT NOT NULL DEFAULT 'read_only',
                        prompt TEXT NOT NULL DEFAULT '',
                        case_id TEXT NOT NULL DEFAULT '',
                        auto_wake INTEGER NOT NULL DEFAULT 0,
                        timeout_secs INTEGER NOT NULL DEFAULT 90,
                        status TEXT NOT NULL DEFAULT 'QUEUED',
                        exit_code INTEGER,
                        stdout_excerpt TEXT NOT NULL DEFAULT '',
                        stderr_excerpt TEXT NOT NULL DEFAULT '',
                        diff_text TEXT NOT NULL DEFAULT '',
                        diff_truncated INTEGER NOT NULL DEFAULT 0,
                        summary TEXT NOT NULL DEFAULT '',
                        error TEXT NOT NULL DEFAULT '',
                        started_at TEXT NOT NULL DEFAULT '',
                        finished_at TEXT NOT NULL DEFAULT '',
                        elapsed_ms INTEGER NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_cli_runs_created_at
                        ON cli_agent_runs(created_at DESC);

                    CREATE TABLE IF NOT EXISTS fleet_receipts (
                        id TEXT PRIMARY KEY,
                        status TEXT NOT NULL DEFAULT 'outcome_unknown',
                        http_status INTEGER NOT NULL DEFAULT 0,
                        job_id TEXT NOT NULL DEFAULT '',
                        idempotency_key TEXT NOT NULL DEFAULT '',
                        capability TEXT NOT NULL DEFAULT '',
                        source TEXT NOT NULL DEFAULT 'cli_probe',
                        run_id TEXT NOT NULL DEFAULT '',
                        reason_scrubbed TEXT NOT NULL DEFAULT '',
                        output_excerpt TEXT NOT NULL DEFAULT '',
                        last_checked_at TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_fleet_receipts_created_at
                        ON fleet_receipts(created_at DESC);

                    CREATE TABLE IF NOT EXISTS cli_councils (
                        id TEXT PRIMARY KEY,
                        workspace_slug TEXT NOT NULL DEFAULT '',
                        prompt TEXT NOT NULL DEFAULT '',
                        case_id TEXT NOT NULL DEFAULT '',
                        timeout_secs INTEGER NOT NULL DEFAULT 90,
                        status TEXT NOT NULL DEFAULT 'QUEUED',
                        wave INTEGER NOT NULL DEFAULT 1,
                        auto_execute INTEGER NOT NULL DEFAULT 0,
                        luna_run_id TEXT NOT NULL DEFAULT '',
                        astra_run_id TEXT NOT NULL DEFAULT '',
                        blind_map_json TEXT NOT NULL DEFAULT '{}',
                        proposals_json TEXT NOT NULL DEFAULT '[]',
                        arbiter_json TEXT NOT NULL DEFAULT '{}',
                        minority_dissent_json TEXT NOT NULL DEFAULT '{}',
                        digest_sha256 TEXT NOT NULL DEFAULT '',
                        summary TEXT NOT NULL DEFAULT '',
                        error TEXT NOT NULL DEFAULT '',
                        started_at TEXT NOT NULL DEFAULT '',
                        finished_at TEXT NOT NULL DEFAULT '',
                        elapsed_ms INTEGER NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_cli_councils_created_at
                        ON cli_councils(created_at DESC);
                    """
                )
                from ..core.metrics import SCHEMA_SQL as _METRICS_SCHEMA_SQL
                conn.executescript(_METRICS_SCHEMA_SQL)
                soc_cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(social_items)").fetchall()}
                for cname, cdef in (
                    ("format_kind", "TEXT NOT NULL DEFAULT 'post'"),
                    ("article_title", "TEXT NOT NULL DEFAULT ''"),
                    ("cover_path", "TEXT NOT NULL DEFAULT ''"),
                ):
                    if cname not in soc_cols:
                        conn.execute(f"ALTER TABLE social_items ADD COLUMN {cname} {cdef}")
                chat_cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(chat_messages)").fetchall()}
                if "meta_json" not in chat_cols:
                    conn.execute("ALTER TABLE chat_messages ADD COLUMN meta_json TEXT NOT NULL DEFAULT ''")
                cli_cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(cli_agent_runs)").fetchall()}
                for cname, cdef in (
                    ("diff_sha256", "TEXT NOT NULL DEFAULT ''"),
                    ("diff_files_json", "TEXT NOT NULL DEFAULT '[]'"),
                    ("receipt_id", "TEXT NOT NULL DEFAULT ''"),
                ):
                    if cname not in cli_cols:
                        conn.execute(f"ALTER TABLE cli_agent_runs ADD COLUMN {cname} {cdef}")
                rcpt_cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(fleet_receipts)").fetchall()}
                for cname, cdef in (
                    ("artifact_name", "TEXT NOT NULL DEFAULT ''"),
                    ("artifact_sha256", "TEXT NOT NULL DEFAULT ''"),
                    ("artifact_mime", "TEXT NOT NULL DEFAULT ''"),
                ):
                    if cname not in rcpt_cols:
                        conn.execute(f"ALTER TABLE fleet_receipts ADD COLUMN {cname} {cdef}")
                case_cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(investigation_cases)").fetchall()}
                if "pr_checklist_json" not in case_cols:
                    conn.execute("ALTER TABLE investigation_cases ADD COLUMN pr_checklist_json TEXT NOT NULL DEFAULT '{}'")
                now = utc_now()
                seed_runbooks = (
                    (
                        "gh-first-responder",
                        "GitHub First Responder",
                        "github",
                        1,
                        30,
                        json.dumps({
                            "description": "Scan open GitHub issues/PRs lacking a maintainer reply and stage evidence-backed dossiers.",
                            "filter": "unanswered_open",
                            "default_mode": "investigate",
                        }),
                    ),
                    (
                        "gh-upstream-maintainer-watch",
                        "Upstream Maintainer Watch",
                        "github",
                        1,
                        60,
                        json.dumps({
                            "description": "Monitor upstream maintainer responses and recent commits before replying.",
                            "filter": "upstream_watch",
                            "default_mode": "challenge",
                        }),
                    ),
                    (
                        "gh-release-and-hygiene-radar",
                        "Release & Hygiene Radar",
                        "github",
                        1,
                        120,
                        json.dumps({
                            "description": "Watch repository hygiene, release readiness, and stale PRs quietly.",
                            "filter": "release_hygiene",
                            "default_mode": "investigate",
                        }),
                    ),
                    (
                        "x-unanswered-receipt-match",
                        "X Unanswered Receipt Match",
                        "x",
                        1,
                        45,
                        json.dumps({
                            "description": "Match unanswered local X scout/inbox threads against verified receipts; stay silent when low-signal.",
                            "filter": "x_receipt_match",
                            "default_mode": "challenge",
                        }),
                    ),
                )
                for rb_id, rb_name, rb_surf, rb_en, rb_cad, rb_cfg in seed_runbooks:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO automation_runbooks (
                            id, name, surface, enabled, cadence_mins, config_json,
                            last_pulse_at, last_outcome, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, '', '', ?, ?)
                        """,
                        (rb_id, rb_name, rb_surf, rb_en, rb_cad, rb_cfg, now, now),
                    )
                defaults = {
                    "halted": "0",
                    "halt_reason": "",
                    "active_cartridge": "diffuser/qwen3-8b",
                    "samples_seeded": "0",
                    "social_shaker_armed": "1",
                    "social_auto_fetch": "0",
                    "social_niches_json": json.dumps([
                        {
                            "id": "memory",
                            "label": "Local Memory & Context",
                            "query": "(\"agent memory\" OR \"stateful agents\" OR \"sqlite memory\" OR \"memory layer\") (local OR context OR benchmark)",
                            "mode": "top",
                            "enabled": True,
                        },
                        {
                            "id": "arc",
                            "label": "Arc B70 / 140T / NPU",
                            "query": "(\"Arc Pro B70\" OR \"Arc 140T\" OR \"Intel NPU\" OR \"Strix Halo\") (local OR LLM OR vLLM OR llama.cpp)",
                            "mode": "top",
                            "enabled": True,
                        },
                        {
                            "id": "homelab-gpu",
                            "label": "Homelab 3060 / Multi-GPU",
                            "query": "(\"RTX 3060\" OR \"homelab\" OR \"mini PC\") (\"llama.cpp\" OR vLLM OR \"local LLM\" OR \"tok/s\")",
                            "mode": "top",
                            "enabled": True,
                        },
                        {
                            "id": "agents-3d",
                            "label": "Local Agents & Blender 3D",
                            "query": "(\"local agent\" OR \"coding agents\" OR \"headless Blender\" OR \"local 3D\") (homelab OR local OR pipeline)",
                            "mode": "top",
                            "enabled": True,
                        },
                    ]),
                }
                for k, v in defaults.items():
                    conn.execute(
                        "INSERT OR IGNORE INTO system_state (key, value, updated_at) VALUES (?, ?, ?)",
                        (k, v, now),
                    )

                seeded_row = conn.execute(
                    "SELECT value FROM system_state WHERE key = 'samples_seeded'"
                ).fetchone()
                if os.environ.get("CAVALIER_SEED_TEST_SAMPLES") == "1" and seeded_row and seeded_row["value"] != "1":
                    for item in SAMPLE_COMMS:
                        draft = item["draft_text"].encode("utf-8").decode("unicode_escape") if "\\u2014" in item["draft_text"] else item["draft_text"]
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO comms_items (
                                id, is_sample, platform, source_type, author_handle,
                                source_ref, source_title, source_body, draft_text,
                                attachments_json, context_type, status,
                                provenance_tags_json, approval_receipt_json,
                                created_at, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', ?, NULL, ?, ?)
                            """,
                            (
                                item["id"],
                                item["is_sample"],
                                item["platform"],
                                item["source_type"],
                                item["author_handle"],
                                item["source_ref"],
                                item["source_title"],
                                item["source_body"],
                                draft,
                                json.dumps(item["attachments"]),
                                item["context_type"],
                                json.dumps(item["provenance_tags"]),
                                now,
                                now,
                            ),
                        )
                    conn.execute(
                        "UPDATE system_state SET value = '1', updated_at = ? WHERE key = 'samples_seeded'",
                        (now,),
                    )

                # Safe additive columns for Scout ranking & metrics
                existing_cols = {r["name"] for r in conn.execute("PRAGMA table_info(social_items)").fetchall()}
                for col_name, col_def in (
                    ("niche_tag", "TEXT NOT NULL DEFAULT ''"),
                    ("scout_score", "INTEGER NOT NULL DEFAULT 0"),
                    ("scout_angle", "TEXT NOT NULL DEFAULT ''"),
                    ("metrics_json", "TEXT NOT NULL DEFAULT '{}'"),
                    ("laya_label", "TEXT NOT NULL DEFAULT ''"),
                    ("laya_ms", "INTEGER NOT NULL DEFAULT 0"),
                ):
                    if col_name not in existing_cols:
                        conn.execute(f"ALTER TABLE social_items ADD COLUMN {col_name} {col_def}")
                try:
                    cols_cm = {r[1] for r in conn.execute("PRAGMA table_info(chat_messages)").fetchall()}
                    if "thinking_json" not in cols_cm:
                        conn.execute("ALTER TABLE chat_messages ADD COLUMN thinking_json TEXT NOT NULL DEFAULT ''")
                except Exception:
                    pass
                conn.commit()
            finally:
                conn.close()
            self.seed_default_opportunities()

    def get_state(self, key: str, default: str = "") -> str:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT value FROM system_state WHERE key = ?", (key,)).fetchone()
                return row["value"] if row else default
            finally:
                conn.close()

    def set_state(self, key: str, value: str) -> None:
        now = utc_now()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO system_state (key, value, updated_at) VALUES (?, ?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                    (key, value, now),
                )
                conn.commit()
            finally:
                conn.close()

    def is_halted(self) -> tuple[bool, str, str]:
        with self._lock:
            conn = self._connect()
            try:
                h = conn.execute("SELECT value, updated_at FROM system_state WHERE key = 'halted'").fetchone()
                r = conn.execute("SELECT value FROM system_state WHERE key = 'halt_reason'").fetchone()
                halted = bool(h and h["value"] == "1")
                reason = r["value"] if r else ""
                updated_at = h["updated_at"] if h else utc_now()
                return halted, reason, updated_at
            finally:
                conn.close()

    def set_halted(self, halted: bool, reason: str = "") -> dict[str, Any]:
        now = utc_now()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO system_state (key, value, updated_at) VALUES ('halted', ?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                    ("1" if halted else "0", now),
                )
                conn.execute(
                    "INSERT INTO system_state (key, value, updated_at) VALUES ('halt_reason', ?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                    (reason.strip(), now),
                )
                conn.execute(
                    "INSERT INTO audit_log (ts, action, target_id, detail) VALUES (?, ?, ?, ?)",
                    (now, "HALT_ENGAGED" if halted else "HALT_RELEASED", "SYSTEM", reason.strip() or ("Operator engaged HALT" if halted else "Operator released HALT")),
                )
                conn.commit()
            finally:
                conn.close()
        return {"halted": halted, "reason": reason.strip(), "updated_at": now}

    def log_audit(self, action: str, target_id: str | None, detail: str) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO audit_log (ts, action, target_id, detail) VALUES (?, ?, ?, ?)",
                    (utc_now(), action, target_id, detail),
                )
                conn.commit()
            finally:
                conn.close()

    def _row_to_comms(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "is_sample": bool(row["is_sample"]),
            "platform": row["platform"],
            "source_type": row["source_type"],
            "author_handle": row["author_handle"],
            "source_ref": row["source_ref"],
            "source_title": row["source_title"],
            "source_body": row["source_body"],
            "draft_text": row["draft_text"],
            "attachments": json.loads(row["attachments_json"] or "[]"),
            "context_type": row["context_type"],
            "status": row["status"],
            "provenance_tags": json.loads(row["provenance_tags_json"] or "[]"),
            "approval_receipt": json.loads(row["approval_receipt_json"]) if row["approval_receipt_json"] else None,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_comms(self, status: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                if status and status.upper() != "ALL":
                    rows = conn.execute(
                        "SELECT * FROM comms_items WHERE status = ? ORDER BY updated_at DESC, id ASC",
                        (status.upper(),),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM comms_items ORDER BY CASE status WHEN 'PENDING' THEN 0 WHEN 'HELD' THEN 1 WHEN 'STAGED' THEN 2 ELSE 3 END, updated_at DESC, id ASC"
                    ).fetchall()
                return [self._row_to_comms(r) for r in rows]
            finally:
                conn.close()

    def get_comms(self, item_id: str) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM comms_items WHERE id = ?", (item_id,)).fetchone()
                return self._row_to_comms(row) if row else None
            finally:
                conn.close()

    def count_pending_comms(self) -> int:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT COUNT(*) AS c FROM comms_items WHERE status = 'PENDING'").fetchone()
                return int(row["c"]) if row else 0
            finally:
                conn.close()

    def ingest_comms(self, payload: dict[str, Any], *, restrict_ingest: bool = False) -> dict[str, Any]:
        now = utc_now()
        item_id = str(payload.get("id") or f"CM-{secrets.token_hex(3).upper()}")
        platform = str(payload.get("platform") or "x").strip().lower()
        if platform not in {"x", "github", "youtube"}:
            platform = "x"
        source_type = str(payload.get("source_type") or "mention").strip().lower()
        author_handle = str(payload.get("author_handle") or "@unknown").strip()
        source_ref = str(payload.get("source_ref") or f"{platform.upper()} Live Ingest").strip()
        source_title = str(payload.get("source_title") or f"Incoming {platform.upper()} {source_type}").strip()
        source_body = str(payload.get("source_body") or "").strip()
        draft_text = str(payload.get("draft_text") or "").strip()
        attachments = payload.get("attachments") or []
        context_type = str(payload.get("context_type") or "general").strip().lower()
        tags = payload.get("provenance_tags") or [platform, "brand_rules", "approval_tiers"]
        req_status = str(payload.get("status") or "PENDING").strip().upper()
        if restrict_ingest:
            init_status = req_status if req_status in ("PENDING", "WAITING_OPERATOR") else "PENDING"
        else:
            init_status = "PENDING"

        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO comms_items (
                        id, is_sample, platform, source_type, author_handle,
                        source_ref, source_title, source_body, draft_text,
                        attachments_json, context_type, status,
                        provenance_tags_json, approval_receipt_json,
                        created_at, updated_at
                    ) VALUES (?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        draft_text=CASE
                            WHEN comms_items.status IN ('APPROVED','DISMISSED','ARCHIVED') THEN comms_items.draft_text
                            ELSE excluded.draft_text
                        END,
                        status=CASE
                            WHEN comms_items.status IN ('APPROVED','DISMISSED','ARCHIVED') THEN comms_items.status
                            ELSE excluded.status
                        END,
                        updated_at=CASE
                            WHEN comms_items.status IN ('APPROVED','DISMISSED','ARCHIVED') THEN comms_items.updated_at
                            ELSE excluded.updated_at
                        END
                    """,
                    (
                        item_id,
                        platform,
                        source_type,
                        author_handle,
                        source_ref,
                        source_title,
                        source_body,
                        draft_text,
                        json.dumps(attachments),
                        context_type,
                        init_status,
                        json.dumps(tags),
                        now,
                        now,
                    ),
                )
                conn.execute(
                    "INSERT INTO audit_log (ts, action, target_id, detail) VALUES (?, 'COMMS_INGEST', ?, ?)",
                    (now, item_id, f"Ingested {platform}/{source_type} from {author_handle}"),
                )
                conn.commit()
            finally:
                conn.close()
        return self.get_comms(item_id)  # type: ignore[return-value]

    def update_comms_draft(
        self,
        item_id: str,
        draft_text: str,
        attachments: list[dict[str, str]] | None = None,
        context_type: str | None = None,
        *,
        allow_terminal_edit: bool = False,
    ) -> dict[str, Any] | None:
        now = utc_now()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM comms_items WHERE id = ?", (item_id,)).fetchone()
                if not row:
                    return None
                if not allow_terminal_edit and str(row["status"] or "").upper() in ("APPROVED", "DISMISSED", "ARCHIVED"):
                    return None
                att_json = json.dumps(attachments) if attachments is not None else row["attachments_json"]
                ctx = context_type if context_type is not None else row["context_type"]
                conn.execute(
                    "UPDATE comms_items SET draft_text = ?, attachments_json = ?, context_type = ?, updated_at = ? WHERE id = ?",
                    (draft_text, att_json, ctx, now, item_id),
                )
                conn.execute(
                    "INSERT INTO audit_log (ts, action, target_id, detail) VALUES (?, 'COMMS_EDIT', ?, 'Operator updated draft text')",
                    (now, item_id),
                )
                conn.commit()
            finally:
                conn.close()
        return self.get_comms(item_id)

    def set_comms_status(
        self,
        item_id: str,
        status: str,
        approval_receipt: dict[str, Any] | None = None,
        *,
        allow_terminal_edit: bool = False,
    ) -> dict[str, Any] | None:
        now = utc_now()
        next_status = str(status or "").strip().upper()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM comms_items WHERE id = ?", (item_id,)).fetchone()
                if not row:
                    return None
                cur_status = str(row["status"] or "").upper()
                if not allow_terminal_edit and cur_status in ("APPROVED", "DISMISSED", "ARCHIVED") and next_status != cur_status:
                    return None
                receipt_json = json.dumps(approval_receipt) if approval_receipt is not None else row["approval_receipt_json"]
                conn.execute(
                    "UPDATE comms_items SET status = ?, approval_receipt_json = ?, updated_at = ? WHERE id = ?",
                    (next_status, receipt_json, now, item_id),
                )
                conn.execute(
                    "INSERT INTO audit_log (ts, action, target_id, detail) VALUES (?, ?, ?, ?)",
                    (now, f"COMMS_{next_status}", item_id, f"Status transitioned to {next_status}"),
                )
                conn.commit()
            finally:
                conn.close()
        return self.get_comms(item_id)

    def _row_to_dispatch(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "source_comms_id": row["source_comms_id"],
            "platform": row["platform"],
            "target_ref": row["target_ref"],
            "body": row["body"],
            "attachments": json.loads(row["attachments_json"] or "[]"),
            "context_type": row["context_type"],
            "schedule_mode": row["schedule_mode"],
            "scheduled_for": row["scheduled_for"],
            "status": row["status"],
            "cartridge_id": row["cartridge_id"],
            "receipt_id": row["receipt_id"],
            "preflight": json.loads(row["preflight_json"] or "{}"),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def create_dispatch(
        self,
        platform: str,
        target_ref: str,
        body: str,
        attachments: list[dict[str, str]],
        context_type: str,
        preflight: dict[str, Any],
        cartridge_id: str,
        schedule_mode: str = "STAGE_DRY_RUN",
        scheduled_for: str | None = None,
        source_comms_id: str | None = None,
    ) -> dict[str, Any]:
        now = utc_now()
        dispatch_id = f"DP-{secrets.token_hex(3).upper()}"
        receipt_id = f"DRY-{secrets.token_hex(4).upper()}"
        status = "STAGED_DRY_RUN"
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO dispatch_queue (
                        id, source_comms_id, platform, target_ref, body,
                        attachments_json, context_type, schedule_mode, scheduled_for,
                        status, cartridge_id, receipt_id, preflight_json,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        dispatch_id,
                        source_comms_id,
                        platform,
                        target_ref,
                        body,
                        json.dumps(attachments),
                        context_type,
                        schedule_mode,
                        scheduled_for,
                        status,
                        cartridge_id,
                        receipt_id,
                        json.dumps(preflight),
                        now,
                        now,
                    ),
                )
                conn.execute(
                    "INSERT INTO audit_log (ts, action, target_id, detail) VALUES (?, 'DISPATCH_STAGED', ?, ?)",
                    (now, dispatch_id, f"Staged dry-run receipt {receipt_id} on {platform} ({cartridge_id})"),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM dispatch_queue WHERE id = ?", (dispatch_id,)).fetchone()
                return self._row_to_dispatch(row)
            finally:
                conn.close()

    def list_dispatches(self) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT * FROM dispatch_queue ORDER BY created_at DESC LIMIT 50").fetchall()
                return [self._row_to_dispatch(r) for r in rows]
            finally:
                conn.close()

    def update_dispatch_status(self, dispatch_id: str, status: str) -> dict[str, Any] | None:
        now = utc_now()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM dispatch_queue WHERE id = ?", (dispatch_id,)).fetchone()
                if not row:
                    return None
                conn.execute(
                    "UPDATE dispatch_queue SET status = ?, updated_at = ? WHERE id = ?",
                    (status, now, dispatch_id),
                )
                conn.execute(
                    "INSERT INTO audit_log (ts, action, target_id, detail) VALUES (?, ?, ?, ?)",
                    (now, f"DISPATCH_{status}", dispatch_id, f"Dispatch status set to {status}"),
                )
                conn.commit()
                row2 = conn.execute("SELECT * FROM dispatch_queue WHERE id = ?", (dispatch_id,)).fetchone()
                return self._row_to_dispatch(row2)
            finally:
                conn.close()

    def add_chat_message(
        self,
        role: str,
        content: str,
        backend: str = "",
        model: str = "",
        latency_ms: int | None = None,
        thinking: dict[str, Any] | None = None,
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = utc_now()
        thinking_s = json.dumps(thinking) if thinking else ""
        meta_s = json.dumps(meta) if meta else ""
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "INSERT INTO chat_messages (role, content, backend, model, latency_ms, created_at, thinking_json, meta_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (role, content, backend, model, latency_ms, now, thinking_s, meta_s),
                )
                conn.commit()
                return {
                    "id": cur.lastrowid,
                    "role": role,
                    "content": content,
                    "backend": backend,
                    "model": model,
                    "latency_ms": latency_ms,
                    "created_at": now,
                    "thinking": thinking or None,
                    "meta": meta or None,
                }
            finally:
                conn.close()

    def list_chat_messages(self, limit: int = 80) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT id, role, content, backend, model, latency_ms, created_at, thinking_json, meta_json FROM chat_messages ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
                out = []
                for r in reversed(rows):
                    d = dict(r)
                    raw_th = d.pop("thinking_json", "") or ""
                    raw_meta = d.pop("meta_json", "") or ""
                    try:
                        d["thinking"] = json.loads(raw_th) if raw_th else None
                    except Exception:
                        d["thinking"] = None
                    try:
                        d["meta"] = json.loads(raw_meta) if raw_meta else None
                    except Exception:
                        d["meta"] = None
                    out.append(d)
                return out
            finally:
                conn.close()

    def clear_sample_comms(self) -> int:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM comms_items WHERE is_sample = 1")
                deleted = cur.rowcount or 0
                conn.commit()
            finally:
                conn.close()
        self.log_audit("CLEAR_SAMPLES", "comms", f"Removed {deleted} onboarding sample item(s)")
        return deleted

    def list_recent_audit(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT id, ts, action, target_id, detail FROM audit_log ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()


    def max_audit_id(self) -> int:
        """Cheap cursor for the live stream: highest audit_log row id (0 when empty)."""
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT COALESCE(MAX(id), 0) AS m FROM audit_log").fetchone()
                return int(row["m"] or 0)
            finally:
                conn.close()

    def timeline_sources(self, limit: int = 40) -> dict[str, list[dict[str, Any]]]:
        """Raw rows for the Mission Timeline: recent audit events (minus PIN gate noise),
        shipped social items with live URLs, and recent INBOX mentions. Read-only."""
        lim = max(1, min(int(limit), 200))
        with self._lock:
            conn = self._connect()
            try:
                audit = conn.execute(
                    "SELECT id, ts, action, target_id, detail FROM audit_log "
                    "WHERE action NOT LIKE 'AUTH_%' ORDER BY id DESC LIMIT ?",
                    (lim,),
                ).fetchall()
                shipped = conn.execute(
                    "SELECT id, kind, author_handle, live_url, "
                    "COALESCE(NULLIF(shipped_at_utc, ''), updated_at) AS ts "
                    "FROM social_items WHERE status = 'SHIPPED' ORDER BY ts DESC LIMIT ?",
                    (lim,),
                ).fetchall()
                mentions = conn.execute(
                    "SELECT id, kind, author_handle, source_text, created_at AS ts "
                    "FROM social_items WHERE status = 'INBOX' AND kind NOT IN ('scout', 'studio', 'new_post') "
                    "ORDER BY created_at DESC LIMIT ?",
                    (lim,),
                ).fetchall()
                return {
                    "audit": [dict(r) for r in audit],
                    "shipped": [dict(r) for r in shipped],
                    "mentions": [dict(r) for r in mentions],
                }
            finally:
                conn.close()

    # ---- Social Inbox, Cavalier Proof, and Shaker Dispatch Queue ----

    def _row_to_social(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        for jkey, outkey, fallback in (
            ("proof_notes_json", "proof_notes", []),
            ("proof_preflight_json", "proof_preflight", {}),
            ("laya_verdict_json", "laya_verdict", {}),
        ):
            raw = d.pop(jkey, "")
            try:
                d[outkey] = json.loads(raw) if raw else fallback
            except Exception:
                d[outkey] = fallback
        return d

    def list_social_items(self, bucket: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                if bucket == "scout":
                    rows = conn.execute(
                        "SELECT * FROM social_items WHERE kind = 'scout' AND status IN ('INBOX','DRAFTING','PROOFED') "
                        "ORDER BY scout_score DESC, updated_at DESC LIMIT 60"
                    ).fetchall()
                elif bucket == "inbox":
                    rows = conn.execute(
                        "SELECT * FROM social_items WHERE kind != 'scout' AND status IN ('INBOX','DRAFTING','PROOFED') ORDER BY updated_at DESC"
                    ).fetchall()
                elif bucket == "queue":
                    rows = conn.execute(
                        "SELECT * FROM social_items WHERE status IN ('SAVED','QUEUED','SHIPPING','FAILED') "
                        "ORDER BY CASE status WHEN 'SHIPPING' THEN 0 WHEN 'QUEUED' THEN 1 WHEN 'SAVED' THEN 2 ELSE 3 END, "
                        "CASE WHEN scheduled_at_utc = '' THEN '9999' ELSE scheduled_at_utc END ASC, updated_at DESC"
                    ).fetchall()
                elif bucket == "shipped":
                    rows = conn.execute(
                        "SELECT * FROM social_items WHERE status = 'SHIPPED' ORDER BY shipped_at_utc DESC, updated_at DESC LIMIT 80"
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM social_items WHERE status NOT IN ('ARCHIVED', 'PASSED') ORDER BY updated_at DESC LIMIT 160"
                    ).fetchall()
                return [self._row_to_social(r) for r in rows]
            finally:
                conn.close()

    def get_social_item(self, item_id: str) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM social_items WHERE id = ?", (item_id,)).fetchone()
                return self._row_to_social(row) if row else None
            finally:
                conn.close()

    def count_social_badges(self) -> dict[str, int]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT kind, status, COUNT(*) AS c FROM social_items GROUP BY kind, status").fetchall()
                inbox = scout = studio = saved = queued = shipped = shipping = 0
                for r in rows:
                    k, st, c = r["kind"], r["status"], int(r["c"])
                    if k in ("studio", "new_post") and st in ("INBOX", "DRAFTING", "PROOFED", "SAVED"):
                        studio += c
                    elif st in ("INBOX", "DRAFTING", "PROOFED"):
                        if k == "scout":
                            scout += c
                        else:
                            inbox += c
                    elif st == "SAVED":
                        saved += c
                    elif st in ("QUEUED", "SHIPPING"):
                        queued += c
                        if st == "SHIPPING":
                            shipping += c
                    elif st == "SHIPPED":
                        shipped += c
                return {"scout": scout, "studio": studio, "inbox": inbox, "saved": saved, "queued": queued, "shipped": shipped, "shipping": shipping}
            finally:
                conn.close()

    def ingest_social_items(self, items: list[dict[str, Any]], *, allow_privileged: bool = False) -> dict[str, Any]:
        now = utc_now()
        added = 0
        skipped = 0
        created_ids: list[str] = []
        safe_statuses = ("INBOX", "DRAFTING", "PROOFED", "SAVED", "WAITING_OPERATOR", "SCOUT")
        with self._lock:
            conn = self._connect()
            try:
                for raw in items:
                    if not isinstance(raw, dict):
                        continue
                    ext_id = str(raw.get("external_id") or "").strip() or None
                    if ext_id:
                        exists = conn.execute("SELECT id FROM social_items WHERE external_id = ?", (ext_id,)).fetchone()
                        if exists:
                            skipped += 1
                            continue
                    item_id = f"SOC-{secrets.token_hex(4).upper()}"
                    kind = str(raw.get("kind") or "comment")[:24]
                    status = str(raw.get("status") or "INBOX").upper()
                    if not allow_privileged or status not in (*safe_statuses, "QUEUED", "SCHEDULED"):
                        if status not in ("INBOX", "DRAFTING", "PROOFED", "SAVED", "WAITING_OPERATOR"):
                            status = "INBOX"
                    user_reply = str(raw.get("user_reply") or "")
                    fmt = str(raw.get("format_kind") or "post").strip().lower()
                    if fmt not in ("post", "thread", "article", "x_article", "video", "reply"):
                        fmt = "post"
                    conn.execute(
                        """
                        INSERT INTO social_items (
                            id, platform, kind, external_id, author_handle, author_name,
                            source_text, source_url, parent_url, source_created_at,
                            user_reply, final_text, media_path, status,
                            niche_tag, scout_score, scout_angle, metrics_json,
                            laya_label, laya_ms, format_kind, article_title, cover_path,
                            created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            item_id,
                            str(raw.get("platform") or "x")[:24],
                            kind,
                            ext_id,
                            str(raw.get("author_handle") or "")[:80],
                            str(raw.get("author_name") or "")[:120],
                            str(raw.get("source_text") or "")[:2000],
                            public_https_url(raw.get("source_url")),
                            public_https_url(raw.get("parent_url")),
                            str(raw.get("source_created_at") or "")[:64],
                            user_reply[:2000],
                            (user_reply[:2000] if (allow_privileged and status == "SAVED") else ""),
                            _safe_media_path_value(raw.get("media_path")),
                            status,
                            str(raw.get("niche_tag") or "")[:64],
                            _safe_int(raw.get("scout_score"), 0, 0, 100),
                            str(raw.get("scout_angle") or "")[:320],
                            json.dumps(raw.get("metrics") if isinstance(raw.get("metrics"), dict) else {}),
                            _laya_label(raw.get("laya_label")),
                            _safe_int(raw.get("laya_ms"), 0, 0, 60000),
                            fmt,
                            str(raw.get("article_title") or "")[:240],
                            _safe_media_path_value(raw.get("cover_path")),
                            now,
                            now,
                        ),
                    )
                    added += 1
                    created_ids.append(item_id)
                conn.commit()
            finally:
                conn.close()
        if added:
            self.log_audit("SOCIAL_INGEST", ",".join(created_ids[:4]), f"Ingested {added} social item(s), skipped {skipped}")
        return {"added": added, "skipped": skipped, "ids": created_ids}

    def update_social_item(
        self,
        item_id: str,
        fields: dict[str, Any],
        *,
        allow_terminal_edit: bool = False,
    ) -> dict[str, Any] | None:
        allowed = {
            "source_text", "source_url", "parent_url", "niche_tag", "user_reply", "proofed_reply", "proof_notes_json", "proof_preflight_json",
            "laya_verdict_json", "final_text", "media_path", "status",
            "scheduled_at_utc", "scheduled_delta_secs", "shipped_at_utc",
            "live_url", "proof_screenshot", "error_message",
            "format_kind", "article_title", "cover_path",
        }
        terminal_statuses = {"SHIPPED", "POSTED", "ARCHIVED"}
        clean: dict[str, Any] = {}
        for k, v in fields.items():
            if k == "proof_notes":
                clean["proof_notes_json"] = json.dumps(v)
            elif k == "proof_preflight":
                clean["proof_preflight_json"] = json.dumps(v)
            elif k == "laya_verdict":
                clean["laya_verdict_json"] = json.dumps(v)
            elif k in ("source_url", "parent_url", "live_url"):
                clean[k] = public_https_url(v)
            elif k in ("media_path", "cover_path"):
                clean[k] = _safe_media_path_value(v)
            elif k in allowed:
                clean[k] = v
        if not clean:
            return self.get_social_item(item_id)
        clean["updated_at"] = utc_now()
        with self._lock:
            conn = self._connect()
            try:
                cur_row = conn.execute("SELECT status FROM social_items WHERE id = ?", (item_id,)).fetchone()
                if not cur_row:
                    return None
                cur_status = str(cur_row["status"] or "").upper()
                if not allow_terminal_edit and cur_status in terminal_statuses:
                    return None
                sets = ", ".join(f"{k} = ?" for k in clean)
                vals = list(clean.values()) + [item_id]
                conn.execute(f"UPDATE social_items SET {sets} WHERE id = ?", vals)
                conn.commit()
            finally:
                conn.close()
        return self.get_social_item(item_id)

    def get_next_due_social_item(self, now_iso: str) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM social_items WHERE status = 'QUEUED' AND scheduled_at_utc != '' AND scheduled_at_utc <= ? "
                    "ORDER BY scheduled_at_utc ASC LIMIT 1",
                    (now_iso,),
                ).fetchone()
                return self._row_to_social(row) if row else None
            finally:
                conn.close()

    def queue_social_item_in_shaker(self, item_id: str, final_text: str) -> dict[str, Any] | None:
        from ..core.shaker import compute_next_ship_slot, utc_now_dt

        with self._lock:
            conn = self._connect()
            try:
                last_row = conn.execute(
                    "SELECT scheduled_at_utc, scheduled_delta_secs FROM social_items "
                    "WHERE status = 'QUEUED' AND id != ? AND scheduled_at_utc != '' "
                    "ORDER BY scheduled_at_utc DESC LIMIT 1",
                    (item_id,),
                ).fetchone()
                now_dt = utc_now_dt()
                anchor = now_dt
                prev_delta = None
                if last_row:
                    try:
                        last_dt = datetime.fromisoformat(last_row["scheduled_at_utc"])
                        if last_dt > anchor:
                            anchor = last_dt
                    except Exception:
                        pass
                    prev_delta = int(last_row["scheduled_delta_secs"] or 0) or None

                slot = compute_next_ship_slot(anchor_utc=anchor, previous_delta=prev_delta)
                now_str = utc_now()
                conn.execute(
                    """
                    UPDATE social_items
                    SET final_text = ?, status = 'QUEUED', scheduled_at_utc = ?,
                        scheduled_delta_secs = ?, error_message = '', updated_at = ?
                    WHERE id = ?
                    """,
                    (final_text, slot["scheduled_at_utc"], int(slot["delta_secs"]), now_str, item_id),
                )
                conn.commit()
            finally:
                conn.close()
        self.log_audit(
            "SOCIAL_SHAKER_QUEUE",
            item_id,
            f"Queued in Shaker (+{slot['delta_secs']}s -> {slot['scheduled_at_nl']})",
        )
        return self.get_social_item(item_id)

    def reschedule_shaker_queue(self, anchor_utc: datetime | None = None) -> list[dict[str, Any]]:
        from ..core.shaker import compute_next_ship_slot, utc_now_dt

        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT id FROM social_items WHERE status = 'QUEUED' "
                    "ORDER BY CASE WHEN scheduled_at_utc = '' THEN '9999' ELSE scheduled_at_utc END ASC, updated_at ASC"
                ).fetchall()
                anchor = anchor_utc or utc_now_dt()
                prev_delta = None
                now_str = utc_now()
                for row in rows:
                    slot = compute_next_ship_slot(anchor_utc=anchor, previous_delta=prev_delta)
                    conn.execute(
                        "UPDATE social_items SET scheduled_at_utc = ?, scheduled_delta_secs = ?, updated_at = ? WHERE id = ?",
                        (slot["scheduled_at_utc"], int(slot["delta_secs"]), now_str, row["id"]),
                    )
                    anchor = datetime.fromisoformat(slot["scheduled_at_utc"])
                    prev_delta = int(slot["delta_secs"])
                conn.commit()
            finally:
                conn.close()
        return self.list_social_items("queue")

    def queue_social_item_now(
        self,
        item_id: str,
        final_text: str,
        offset_secs: int = 3,
    ) -> dict[str, Any] | None:
        from datetime import datetime, timedelta, timezone
        target_dt = datetime.now(timezone.utc) + timedelta(seconds=max(1, int(offset_secs)))
        updated = self.update_social_item(
            item_id,
            {
                "final_text": final_text,
                "status": "QUEUED",
                "scheduled_at_utc": target_dt.isoformat(),
                "scheduled_delta_secs": max(1, int(offset_secs)),
                "error_message": "",
            },
        )
        if updated:
            self.log_audit("SOCIAL_POST_NOW", item_id, f"Scheduled immediate ship (+{offset_secs}s)")
        return updated


    def pass_scout_item(self, item_id: str) -> dict[str, Any] | None:
        item = self.get_social_item(item_id)
        if not item:
            return None
        self.update_social_item(item_id, {"status": "PASSED"})
        self.log_audit("SOCIAL_SCOUT_PASS", str(item_id), f"Passed scout card {item.get('author_handle') or item_id}")
        remaining = self.list_social_items("scout")
        return {
            "passed_id": item_id,
            "next_card": remaining[0] if remaining else None,
            "counts": self.count_social_badges(),
        }

    def pass_stale_scout_items(self, older_than_hours: float = 12.0) -> dict[str, Any]:
        hours = max(0.0, min(720.0, float(older_than_hours)))
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
        now = utc_now()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "UPDATE social_items SET status = 'PASSED', updated_at = ? "
                    "WHERE kind = 'scout' AND status = 'INBOX' "
                    "AND (user_reply IS NULL OR user_reply = '') "
                    "AND (proofed_reply IS NULL OR proofed_reply = '') "
                    "AND created_at < ?",
                    (now, cutoff),
                )
                passed_count = int(cur.rowcount or 0)
                conn.commit()
            finally:
                conn.close()
        self.log_audit("SOCIAL_SCOUT_PASS_STALE", f"{hours:g}h", f"Passed {passed_count} untouched stale scout item(s)")
        remaining = self.list_social_items("scout")
        return {
            "passed_count": passed_count,
            "older_than_hours": hours,
            "next_card": remaining[0] if remaining else None,
            "counts": self.count_social_badges(),
        }

    def get_repeat_targets(self) -> list[str]:
        from . import playbook_hub
        raw = self.get_state("playbook_repeat_targets", "")
        if not raw:
            return list(playbook_hub.DEFAULT_REPEAT_TARGETS)
        try:
            parsed = json.loads(raw)
        except Exception:
            parsed = []
        return playbook_hub.normalize_repeat_targets(parsed)

    def set_repeat_targets(self, handles: list[str]) -> list[str]:
        from . import playbook_hub
        cleaned = playbook_hub.normalize_repeat_targets(handles)
        self.set_state("playbook_repeat_targets", json.dumps(cleaned))
        self.log_audit("PLAYBOOK_REPEAT_TARGETS", str(len(cleaned)), ", ".join(cleaned[:8]))
        return cleaned

    def get_social_niches(self) -> list[dict[str, Any]]:
        raw = self.get_state("social_niches_json", "[]")
        try:
            data = json.loads(raw)
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def set_social_niches(self, niches: list[dict[str, Any]]) -> list[dict[str, Any]]:
        clean = []
        for idx, n in enumerate(niches[:12]):
            if not isinstance(n, dict):
                continue
            label = str(n.get("label") or "").strip()[:60]
            query = str(n.get("query") or "").strip()[:260]
            if not label or not query:
                continue
            clean.append({
                "id": str(n.get("id") or f"niche-{idx+1}")[:32],
                "label": label,
                "query": query,
                "mode": "live" if str(n.get("mode") or "top").lower() == "live" else "top",
                "enabled": bool(n.get("enabled", True)),
            })
        self.set_state("social_niches_json", json.dumps(clean))
        self.log_audit("SOCIAL_NICHES_UPDATE", "niches", f"Saved {len(clean)} scout niche(s)")
        return clean

    def reorder_studio_thread(self, thread_key: str, ordered_ids: list[str]) -> int:
        clean_key = (thread_key or "").strip()[:48]
        ids = [str(x).strip() for x in ordered_ids if str(x).strip()]
        if not clean_key or not ids:
            return 0
        total = len(ids)
        now = utc_now()
        updated = 0
        with self._lock:
            conn = self._connect()
            try:
                for idx, item_id in enumerate(ids, 1):
                    new_tag = f"{clean_key} ({idx}/{total})" if total > 1 else clean_key
                    cur = conn.execute(
                        "UPDATE social_items SET niche_tag = ?, updated_at = ? WHERE id = ?",
                        (new_tag, now, item_id),
                    )
                    updated += cur.rowcount or 0
                conn.commit()
            finally:
                conn.close()
        self.log_audit("SOCIAL_THREAD_REORDER", clean_key, f"Reordered {updated} post(s)")
        return updated

    def upsert_live_posts(self, posts: list[dict[str, Any]]) -> int:
        now = utc_now()
        n = 0
        with self._lock:
            conn = self._connect()
            try:
                for p in posts:
                    url = str(p.get("url") or p.get("source_url") or "").strip()
                    txt = str(p.get("text") or p.get("source_text") or "").strip()
                    dt = str(p.get("dt") or p.get("posted_at") or p.get("source_created_at") or "").strip()
                    if not url or not txt:
                        continue
                    conn.execute(
                        "INSERT INTO x_live_posts (url, posted_at, text, synced_at) VALUES (?, ?, ?, ?) "
                        "ON CONFLICT(url) DO UPDATE SET posted_at=excluded.posted_at, text=excluded.text, synced_at=excluded.synced_at",
                        (url, dt, txt[:2000], now),
                    )
                    n += 1
                conn.commit()
            finally:
                conn.close()
        return n

    def find_already_posted_match(self, candidate_text: str) -> dict[str, Any] | None:
        import re as _re
        def _tokens(s: str) -> set[str]:
            words = _re.findall(r"[a-z0-9]{3,}", (s or "").lower())
            stop = {"the", "and", "for", "that", "this", "with", "from", "have", "your", "you", "are", "was", "not", "but", "all", "can", "out"}
            return {w for w in words if w not in stop}

        cand_toks = _tokens(candidate_text)
        if len(cand_toks) < 5:
            return None
        cand_norm = _re.sub(r"\s+", " ", (candidate_text or "").lower()).strip()[:90]

        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT url, posted_at, text FROM x_live_posts").fetchall()
                shipped = conn.execute(
                    "SELECT live_url AS url, shipped_at_utc AS posted_at, final_text AS text FROM social_items WHERE status = 'SHIPPED' AND final_text != ''"
                ).fetchall()
            finally:
                conn.close()

        best = None
        best_sim = 0.0
        for row in list(rows) + list(shipped):
            rtxt = str(row["text"] or "")
            rtoks = _tokens(rtxt)
            if not rtoks:
                continue
            inter = len(cand_toks & rtoks)
            overlap_small = inter / max(1, min(len(cand_toks), len(rtoks)))
            jaccard = inter / max(1, len(cand_toks | rtoks))
            rnorm = _re.sub(r"\s+", " ", rtxt.lower()).strip()[:90]
            hook_hit = bool(cand_norm and rnorm and (cand_norm[:48] in rnorm or rnorm[:48] in cand_norm))
            sim = max(jaccard, overlap_small * 0.78)
            if hook_hit:
                sim = max(sim, 0.90)
            if sim >= 0.48 and sim > best_sim:
                best_sim = sim
                best = {
                    "url": str(row["url"] or ""),
                    "posted_at": str(row["posted_at"] or ""),
                    "excerpt": rtxt[:160],
                    "similarity": round(sim, 2),
                }
        return best

    def _clean_line(self, raw: Any, limit: int) -> str:
        text = redact_private("" if raw is None else str(raw))
        text = re.sub(r"[\r\n\t]+", " ", text)
        text = re.sub(r" {2,}", " ", text).strip()
        return text[:limit]

    def _slugify(self, title: str) -> str:
        slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
        return (slug or "prospect")[:80]

    def _clean_slug(self, raw: Any) -> str:
        slug = self._clean_line(raw, 80).lower()
        if not slug:
            return ""
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug):
            raise ValueError("Slug must be lowercase words separated by hyphens")
        return slug

    def _https_url(self, raw: Any) -> str:
        url = self._clean_line(raw, 500)
        if not url:
            return ""
        if not url.startswith("https://") or any(ch.isspace() for ch in url):
            raise ValueError("URLs must start with https:// or be empty")
        if not public_https_url(url):
            raise ValueError("URLs must be public https:// links")
        return url

    def _enum(self, raw: Any, allowed: tuple[str, ...], label: str, default: str) -> str:
        if raw is None or str(raw).strip() == "":
            value = default
        else:
            value = str(raw).strip().lower()
        if value not in allowed:
            raise ValueError(f"{label} must be one of: {', '.join(allowed)}")
        return value

    def _rank_value(self, raw: Any, default: int = 50) -> int:
        if raw is None or raw == "":
            return default
        if isinstance(raw, bool):
            raise ValueError("Rank must be a number from 1 to 999")
        try:
            rank = int(raw)
        except (TypeError, ValueError):
            raise ValueError("Rank must be a number from 1 to 999")
        if rank < 1 or rank > 999:
            raise ValueError("Rank must be a number from 1 to 999")
        return rank

    def _verified_value(self, raw: Any, default: int = 0) -> int:
        if raw is None or raw == "":
            return 1 if default else 0
        if isinstance(raw, bool):
            return 1 if raw else 0
        if isinstance(raw, (int, float)) and int(raw) in (0, 1) and int(raw) == raw:
            return int(raw)
        token = str(raw).strip().lower()
        if token in ("1", "true", "yes"):
            return 1
        if token in ("0", "false", "no"):
            return 0
        raise ValueError("rules_verified must be true or false")

    def _row_to_opportunity(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": int(row["id"]),
            "slug": row["slug"],
            "title": row["title"],
            "category": row["category"],
            "rank": int(row["rank"]),
            "prize": row["prize"],
            "deadline_nst": row["deadline_nst"],
            "eligibility": row["eligibility"],
            "official_url": row["official_url"],
            "rules_url": row["rules_url"],
            "rules_verified": int(row["rules_verified"] or 0),
            "identity_track": row["identity_track"],
            "status": row["status"],
            "blocker": row["blocker"],
            "next_step": row["next_step"],
            "niche_fit": row["niche_fit"],
            "notes": row["notes"],
            "source_query": row["source_query"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_opportunities(self, status: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM opportunities"
        args: tuple[Any, ...] = ()
        if status:
            clean = self._enum(status, OPP_STATUSES, "Status", "new")
            sql += " WHERE status = ?"
            args = (clean,)
        sql += " ORDER BY rank ASC, id ASC"
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(sql, args).fetchall()
                return [self._row_to_opportunity(row) for row in rows]
            finally:
                conn.close()

    def _merged_opportunity(self, existing: sqlite3.Row | None, data: dict[str, Any], from_bridge: bool) -> dict[str, Any]:
        def pick(key: str, limit: int, default: str = "") -> str:
            if key in data:
                return self._clean_line(data.get(key), limit)
            if existing is not None:
                return str(existing[key] or "")
            return default

        title = pick("title", 180)
        if not title:
            raise ValueError("Title is required")
        slug = self._clean_slug(data.get("slug")) if "slug" in data and str(data.get("slug") or "").strip() else ""
        if not slug and existing is not None:
            slug = str(existing["slug"])
        if not slug:
            slug = self._slugify(title)
        category = self._enum(
            data.get("category") if "category" in data else (existing["category"] if existing is not None else None),
            OPP_CATEGORIES,
            "Category",
            "giveaway",
        )
        track = self._enum(
            data.get("identity_track") if "identity_track" in data else (existing["identity_track"] if existing is not None else None),
            OPP_TRACKS,
            "Identity track",
            "personal",
        )
        requested = self._enum(
            data.get("status") if "status" in data else (existing["status"] if existing is not None else None),
            OPP_STATUSES,
            "Status",
            "new",
        )
        if from_bridge:
            if existing is not None and str(existing["status"]) in OPP_PROTECTED_STATUSES:
                status = str(existing["status"])
            elif requested in OPP_BRIDGE_STATUSES and ("status" in data or existing is None):
                status = requested
            elif existing is not None:
                status = str(existing["status"])
            else:
                status = "new"
        else:
            status = requested
        rank_raw = data.get("rank") if "rank" in data else (existing["rank"] if existing is not None else 50)
        verified_raw = data.get("rules_verified") if "rules_verified" in data else (existing["rules_verified"] if existing is not None else 0)
        return {
            "slug": slug,
            "title": title,
            "category": category,
            "rank": self._rank_value(rank_raw, 50),
            "prize": pick("prize", 240),
            "deadline_nst": pick("deadline_nst", 160),
            "eligibility": pick("eligibility", 400),
            "official_url": self._https_url(data.get("official_url") if "official_url" in data else (existing["official_url"] if existing is not None else "")),
            "rules_url": self._https_url(data.get("rules_url") if "rules_url" in data else (existing["rules_url"] if existing is not None else "")),
            "rules_verified": self._verified_value(verified_raw, 0),
            "identity_track": track,
            "status": status,
            "blocker": pick("blocker", 500),
            "next_step": pick("next_step", 500),
            "niche_fit": pick("niche_fit", 400),
            "notes": pick("notes", 1000),
            "source_query": pick("source_query", 300),
        }

    def upsert_opportunity(self, data: dict[str, Any], from_bridge: bool = False) -> dict[str, Any]:
        if not isinstance(data, dict):
            raise ValueError("Opportunity must be an object")
        with self._lock:
            conn = self._connect()
            try:
                slug_hint = self._clean_slug(data.get("slug")) if str(data.get("slug") or "").strip() else ""
                if not slug_hint:
                    title_hint = self._clean_line(data.get("title"), 180)
                    slug_hint = self._slugify(title_hint) if title_hint else ""
                existing = None
                if slug_hint:
                    existing = conn.execute("SELECT * FROM opportunities WHERE slug = ?", (slug_hint,)).fetchone()
                merged = self._merged_opportunity(existing, data, from_bridge)
                if existing is None and merged["slug"] != slug_hint:
                    existing = conn.execute("SELECT * FROM opportunities WHERE slug = ?", (merged["slug"],)).fetchone()
                    if existing is not None:
                        merged = self._merged_opportunity(existing, data, from_bridge)
                now = utc_now()
                if existing is None:
                    cur = conn.execute(
                        """
                        INSERT INTO opportunities (
                            slug, title, category, rank, prize, deadline_nst, eligibility,
                            official_url, rules_url, rules_verified, identity_track, status,
                            blocker, next_step, niche_fit, notes, source_query, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            merged["slug"], merged["title"], merged["category"], merged["rank"], merged["prize"],
                            merged["deadline_nst"], merged["eligibility"], merged["official_url"], merged["rules_url"],
                            merged["rules_verified"], merged["identity_track"], merged["status"], merged["blocker"],
                            merged["next_step"], merged["niche_fit"], merged["notes"], merged["source_query"], now, now,
                        ),
                    )
                    opp_id = int(cur.lastrowid)
                else:
                    conn.execute(
                        """
                        UPDATE opportunities SET
                            slug = ?, title = ?, category = ?, rank = ?, prize = ?, deadline_nst = ?,
                            eligibility = ?, official_url = ?, rules_url = ?, rules_verified = ?,
                            identity_track = ?, status = ?, blocker = ?, next_step = ?, niche_fit = ?,
                            notes = ?, source_query = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            merged["slug"], merged["title"], merged["category"], merged["rank"], merged["prize"],
                            merged["deadline_nst"], merged["eligibility"], merged["official_url"], merged["rules_url"],
                            merged["rules_verified"], merged["identity_track"], merged["status"], merged["blocker"],
                            merged["next_step"], merged["niche_fit"], merged["notes"], merged["source_query"], now,
                            int(existing["id"]),
                        ),
                    )
                    opp_id = int(existing["id"])
                conn.commit()
                row = conn.execute("SELECT * FROM opportunities WHERE id = ?", (opp_id,)).fetchone()
                return self._row_to_opportunity(row)
            except sqlite3.IntegrityError:
                raise ValueError("That slug is already tracked")
            finally:
                conn.close()

    def update_opportunity(self, opp_id: int, patch: dict[str, Any]) -> dict[str, Any] | None:
        if not isinstance(patch, dict):
            raise ValueError("Patch must be an object")
        try:
            opp_id = int(opp_id)
        except (TypeError, ValueError):
            return None
        changes: dict[str, Any] = {}
        if "status" in patch:
            changes["status"] = self._enum(patch.get("status"), OPP_STATUSES, "Status", "new")
        if "blocker" in patch:
            changes["blocker"] = self._clean_line(patch.get("blocker"), 500)
        if "next_step" in patch:
            changes["next_step"] = self._clean_line(patch.get("next_step"), 500)
        if "notes" in patch:
            changes["notes"] = self._clean_line(patch.get("notes"), 1000)
        if "rules_verified" in patch:
            changes["rules_verified"] = self._verified_value(patch.get("rules_verified"), 0)
        if "rank" in patch:
            changes["rank"] = self._rank_value(patch.get("rank"), 50)
        if not changes:
            raise ValueError("Choose a status, blocker, next step, rules check, note, or rank to update")
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM opportunities WHERE id = ?", (opp_id,)).fetchone()
                if row is None:
                    return None
                sets = ", ".join(f"{key} = ?" for key in changes)
                now = utc_now()
                conn.execute(
                    f"UPDATE opportunities SET {sets}, updated_at = ? WHERE id = ?",
                    (*changes.values(), now, opp_id),
                )
                conn.commit()
                saved = conn.execute("SELECT * FROM opportunities WHERE id = ?", (opp_id,)).fetchone()
                return self._row_to_opportunity(saved)
            finally:
                conn.close()

    def delete_opportunity(self, opp_id: int) -> bool:
        try:
            opp_id = int(opp_id)
        except (TypeError, ValueError):
            return False
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM opportunities WHERE id = ?", (opp_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def seed_default_opportunities(self) -> int:
        """Insert the default shortlist only when the table is empty."""
        with self._lock:
            conn = self._connect()
            try:
                count = int(conn.execute("SELECT COUNT(*) AS c FROM opportunities").fetchone()["c"])
                if count:
                    return 0
                now = utc_now()
                for item in DEFAULT_OPPORTUNITIES:
                    conn.execute(
                        """
                        INSERT INTO opportunities (
                            slug, title, category, rank, prize, deadline_nst, eligibility,
                            official_url, rules_url, rules_verified, identity_track, status,
                            blocker, next_step, niche_fit, notes, source_query, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', '', ?, ?)
                        """,
                        (
                            item["slug"], item["title"], item["category"], int(item["rank"]), item["prize"],
                            item["deadline_nst"], item["eligibility"], item["official_url"], item["rules_url"],
                            int(item["rules_verified"]), item["identity_track"], item["status"], item["blocker"],
                            item["next_step"], item["niche_fit"], now, now,
                        ),
                    )
                conn.commit()
                return len(DEFAULT_OPPORTUNITIES)
            finally:
                conn.close()

    def list_daily_goals(self, date_nst: str) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT id, title, project_id, status, date_nst, created_at, updated_at "
                    "FROM daily_goals WHERE date_nst = ? ORDER BY id ASC",
                    (date_nst,),
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def create_daily_goal(self, title: str, project_id: str, date_nst: str) -> dict[str, Any]:
        now = utc_now()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "INSERT INTO daily_goals (title, project_id, status, date_nst, created_at, updated_at) "
                    "VALUES (?, ?, 'open', ?, ?, ?)",
                    (title, project_id, date_nst, now, now),
                )
                conn.commit()
                row = conn.execute(
                    "SELECT id, title, project_id, status, date_nst, created_at, updated_at "
                    "FROM daily_goals WHERE id = ?",
                    (int(cur.lastrowid),),
                ).fetchone()
                return dict(row)
            finally:
                conn.close()

    def update_daily_goal_status(self, goal_id: int, status: str) -> dict[str, Any] | None:
        now = utc_now()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "UPDATE daily_goals SET status = ?, updated_at = ? WHERE id = ?",
                    (status, now, int(goal_id)),
                )
                conn.commit()
                if cur.rowcount <= 0:
                    return None
                row = conn.execute(
                    "SELECT id, title, project_id, status, date_nst, created_at, updated_at "
                    "FROM daily_goals WHERE id = ?",
                    (int(goal_id),),
                ).fetchone()
                return dict(row) if row else None
            finally:
                conn.close()

    def list_project_priorities(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT project_id, lane, priority, owner_lane, blocker, notes, updated_at "
                    "FROM project_priorities"
                ).fetchall()
                return {str(r["project_id"]): dict(r) for r in rows}
            finally:
                conn.close()

    def upsert_project_priority(
        self,
        project_id: str,
        lane: str,
        priority: str,
        owner_lane: str,
        blocker: str,
        notes: str = "",
    ) -> dict[str, Any]:
        now = utc_now()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO project_priorities (
                        project_id, lane, priority, owner_lane, blocker, notes, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(project_id) DO UPDATE SET
                        lane = excluded.lane,
                        priority = excluded.priority,
                        owner_lane = excluded.owner_lane,
                        blocker = excluded.blocker,
                        notes = excluded.notes,
                        updated_at = excluded.updated_at
                    """,
                    (project_id, lane, priority, owner_lane, blocker, notes, now),
                )
                conn.commit()
                row = conn.execute(
                    "SELECT project_id, lane, priority, owner_lane, blocker, notes, updated_at "
                    "FROM project_priorities WHERE project_id = ?",
                    (project_id,),
                ).fetchone()
                return dict(row)
            finally:
                conn.close()

    # ------------------------------------------------------------------
    # Automations, Living Dossiers & Learned Rules (v1.1)
    # ------------------------------------------------------------------
    @staticmethod
    def _parse_json_field(raw: Any, default: Any) -> Any:
        if not raw:
            return default
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, type(default)) else default
        except Exception:
            return default

    def _row_to_runbook(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": str(row["id"]),
            "name": str(row["name"]),
            "surface": str(row["surface"]),
            "enabled": bool(row["enabled"]),
            "cadence_mins": int(row["cadence_mins"] or 60),
            "config": self._parse_json_field(row["config_json"], {}),
            "last_pulse_at": str(row["last_pulse_at"] or ""),
            "last_outcome": str(row["last_outcome"] or ""),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }

    def list_runbooks(self) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT * FROM automation_runbooks ORDER BY id ASC").fetchall()
                return [self._row_to_runbook(r) for r in rows]
            finally:
                conn.close()

    def get_runbook(self, runbook_id: str) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM automation_runbooks WHERE id = ?", (runbook_id,)).fetchone()
                return self._row_to_runbook(row) if row else None
            finally:
                conn.close()

    def upsert_runbook(self, data: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        rb_id = re.sub(r"[^a-zA-Z0-9._-]", "-", str(data.get("id") or "").strip()).strip("-")[:64]
        if not rb_id:
            rb_id = f"rb-{secrets.token_hex(4)}"
        name = strip_dashes(str(data.get("name") or rb_id).strip())[:120]
        surface = str(data.get("surface") or "github").strip().lower()
        if surface not in ("github", "x", "all"):
            surface = "github"
        enabled = 1 if bool(data.get("enabled", True)) else 0
        try:
            cadence = max(5, min(1440, int(data.get("cadence_mins") or 60)))
        except (TypeError, ValueError):
            cadence = 60
        cfg = data.get("config") if isinstance(data.get("config"), dict) else {}
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute("SELECT * FROM automation_runbooks WHERE id = ?", (rb_id,)).fetchone()
                if existing is None:
                    conn.execute(
                        """
                        INSERT INTO automation_runbooks (
                            id, name, surface, enabled, cadence_mins, config_json,
                            last_pulse_at, last_outcome, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, '', '', ?, ?)
                        """,
                        (rb_id, name, surface, enabled, cadence, json.dumps(cfg), now, now),
                    )
                else:
                    merged_cfg = self._parse_json_field(existing["config_json"], {})
                    merged_cfg.update(cfg)
                    conn.execute(
                        """
                        UPDATE automation_runbooks
                        SET name = ?, surface = ?, enabled = ?, cadence_mins = ?, config_json = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            name if "name" in data else existing["name"],
                            surface if "surface" in data else existing["surface"],
                            enabled if "enabled" in data else existing["enabled"],
                            cadence if "cadence_mins" in data else existing["cadence_mins"],
                            json.dumps(merged_cfg),
                            now,
                            rb_id,
                        ),
                    )
                conn.commit()
                row = conn.execute("SELECT * FROM automation_runbooks WHERE id = ?", (rb_id,)).fetchone()
                return self._row_to_runbook(row)
            finally:
                conn.close()

    def touch_runbook_pulse(self, runbook_id: str, outcome: str) -> None:
        now = utc_now()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE automation_runbooks SET last_pulse_at = ?, last_outcome = ?, updated_at = ? WHERE id = ?",
                    (now, str(outcome or "")[:40], now, runbook_id),
                )
                conn.commit()
            finally:
                conn.close()

    def _row_to_pulse(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": str(row["id"]),
            "runbook_id": str(row["runbook_id"]),
            "dedupe_key": str(row["dedupe_key"]),
            "outcome": str(row["outcome"]),
            "reason": str(row["reason"] or ""),
            "source_url": str(row["source_url"] or ""),
            "case_id": str(row["case_id"] or ""),
            "meta": self._parse_json_field(row["meta_json"], {}),
            "created_at": str(row["created_at"]),
        }

    def record_pulse(
        self,
        runbook_id: str,
        dedupe_key: str,
        outcome: str,
        reason: str = "",
        source_url: str = "",
        case_id: str = "",
        meta: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], bool]:
        now = utc_now()
        pid = f"PLS-{secrets.token_hex(4).upper()}"
        out_clean = str(outcome or "NO_REPLY").strip().upper()
        if out_clean not in ("SURFACED", "NO_REPLY", "ERROR"):
            out_clean = "NO_REPLY"
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute(
                    "SELECT * FROM automation_pulses WHERE dedupe_key = ?",
                    (dedupe_key,),
                ).fetchone()
                if existing is not None:
                    return self._row_to_pulse(existing), False
                conn.execute(
                    """
                    INSERT INTO automation_pulses (
                        id, runbook_id, dedupe_key, outcome, reason, source_url, case_id, meta_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        pid,
                        runbook_id,
                        dedupe_key,
                        out_clean,
                        strip_dashes(str(reason or ""))[:280],
                        str(source_url or "")[:400],
                        str(case_id or "")[:64],
                        json.dumps(meta or {}),
                        now,
                    ),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM automation_pulses WHERE id = ?", (pid,)).fetchone()
                return self._row_to_pulse(row), True
            finally:
                conn.close()

    def list_pulses(self, limit: int = 50, runbook_id: str = "") -> list[dict[str, Any]]:
        lim = max(1, min(200, int(limit or 50)))
        with self._lock:
            conn = self._connect()
            try:
                if runbook_id:
                    rows = conn.execute(
                        "SELECT * FROM automation_pulses WHERE runbook_id = ? ORDER BY created_at DESC LIMIT ?",
                        (runbook_id, lim),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM automation_pulses ORDER BY created_at DESC LIMIT ?",
                        (lim,),
                    ).fetchall()
                return [self._row_to_pulse(r) for r in rows]
            finally:
                conn.close()

    def _row_to_case(self, row: sqlite3.Row) -> dict[str, Any]:
        keys = set(row.keys())
        return {
            "id": str(row["id"]),
            "target_kind": str(row["target_kind"]),
            "target_url": str(row["target_url"] or ""),
            "repo": str(row["repo"] or ""),
            "number": row["number"],
            "source_updated_at": str(row["source_updated_at"] or ""),
            "status": str(row["status"]),
            "verdict": str(row["verdict"] or ""),
            "challenge": self._parse_json_field(row["challenge_json"], {}),
            "council": self._parse_json_field(row["council_json"], {}),
            "tool_trace": self._parse_json_field(row["tool_trace_json"], []),
            "draft_text": str(row["draft_text"] or ""),
            "preflight": self._parse_json_field(row["preflight_json"], {}),
            "approval_digest": str(row["approval_digest"] or ""),
            "evidence_diff": self._parse_json_field(row["evidence_diff_json"], {}),
            "pr_checklist": self._parse_json_field(row["pr_checklist_json"], {}) if "pr_checklist_json" in keys else {},
            "budget": self._parse_json_field(row["budget_json"], {}),
            "runbook_id": str(row["runbook_id"] or ""),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }

    def create_case(self, data: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        cid = str(data.get("id") or "").strip() or f"CASE-{secrets.token_hex(4).upper()}"
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO investigation_cases (
                        id, target_kind, target_url, repo, number, source_updated_at,
                        status, verdict, challenge_json, council_json, tool_trace_json,
                        draft_text, preflight_json, approval_digest, evidence_diff_json,
                        pr_checklist_json, budget_json, runbook_id, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        cid,
                        str(data.get("target_kind") or "prompt")[:40],
                        str(data.get("target_url") or "")[:500],
                        str(data.get("repo") or "")[:120],
                        data.get("number"),
                        str(data.get("source_updated_at") or "")[:64],
                        str(data.get("status") or "OPEN").upper()[:32],
                        str(data.get("verdict") or "")[:40],
                        json.dumps(data.get("challenge") or {}),
                        json.dumps(data.get("council") or {}),
                        json.dumps(data.get("tool_trace") or []),
                        strip_dashes(str(data.get("draft_text") or "")),
                        json.dumps(data.get("preflight") or {}),
                        str(data.get("approval_digest") or "")[:128],
                        json.dumps(data.get("evidence_diff") or {}),
                        json.dumps(data.get("pr_checklist") or {}),
                        json.dumps(data.get("budget") or {}),
                        str(data.get("runbook_id") or "")[:64],
                        now,
                        now,
                    ),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM investigation_cases WHERE id = ?", (cid,)).fetchone()
                return self._row_to_case(row)
            finally:
                conn.close()

    def get_case(self, case_id: str) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM investigation_cases WHERE id = ?", (case_id,)).fetchone()
                return self._row_to_case(row) if row else None
            finally:
                conn.close()

    def list_cases(self, status: str = "", target_kind: str = "", limit: int = 50) -> list[dict[str, Any]]:
        lim = max(1, min(200, int(limit or 50)))
        clauses: list[str] = []
        params: list[Any] = []
        if status and status.upper() != "ALL":
            clauses.append("status = ?")
            params.append(status.upper())
        if target_kind and target_kind.lower() != "all":
            clauses.append("target_kind = ?")
            params.append(target_kind.lower())
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        params.append(lim)
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    f"SELECT * FROM investigation_cases{where} ORDER BY updated_at DESC LIMIT ?",
                    params,
                ).fetchall()
                return [self._row_to_case(r) for r in rows]
            finally:
                conn.close()

    def update_case(self, case_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        now = utc_now()
        json_cols = {
            "challenge": "challenge_json",
            "council": "council_json",
            "tool_trace": "tool_trace_json",
            "preflight": "preflight_json",
            "evidence_diff": "evidence_diff_json",
            "pr_checklist": "pr_checklist_json",
            "budget": "budget_json",
        }
        scalar_cols = {"status", "verdict", "draft_text", "approval_digest", "source_updated_at"}
        sets: list[str] = []
        vals: list[Any] = []
        for k, v in patch.items():
            if k in json_cols:
                sets.append(f"{json_cols[k]} = ?")
                vals.append(json.dumps(v))
            elif k in scalar_cols:
                sets.append(f"{k} = ?")
                vals.append(strip_dashes(str(v or "")) if k == "draft_text" else str(v or ""))
        if not sets:
            return self.get_case(case_id)
        sets.append("updated_at = ?")
        vals.append(now)
        vals.append(case_id)
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(f"UPDATE investigation_cases SET {', '.join(sets)} WHERE id = ?", vals)
                if cur.rowcount == 0:
                    return None
                conn.commit()
                row = conn.execute("SELECT * FROM investigation_cases WHERE id = ?", (case_id,)).fetchone()
                return self._row_to_case(row) if row else None
            finally:
                conn.close()

    def _row_to_rule(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": str(row["id"]),
            "title": str(row["title"]),
            "scope": str(row["scope"]),
            "trigger_pattern": str(row["trigger_pattern"] or ""),
            "action_bias": str(row["action_bias"]),
            "rule_text": str(row["rule_text"] or ""),
            "source_case_id": str(row["source_case_id"] or ""),
            "status": str(row["status"]),
            "replay_report": self._parse_json_field(row["replay_report_json"], {}),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }

    def create_rule(self, data: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        rid = str(data.get("id") or "").strip() or f"RULE-{secrets.token_hex(4).upper()}"
        title = strip_dashes(str(data.get("title") or "Learned rule").strip())[:160]
        scope = str(data.get("scope") or "all").strip().lower()
        if scope not in ("all", "github", "x"):
            scope = "all"
        bias = str(data.get("action_bias") or "NO_REPLY_STAY_SILENT").strip().upper()
        if bias not in ("REPLY_WITH_RECEIPTS", "ASK_CLARIFYING_QUESTION", "NO_REPLY_STAY_SILENT"):
            bias = "NO_REPLY_STAY_SILENT"
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO learned_rules (
                        id, title, scope, trigger_pattern, action_bias, rule_text,
                        source_case_id, status, replay_report_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'PROPOSED', '{}', ?, ?)
                    """,
                    (
                        rid,
                        title,
                        scope,
                        strip_dashes(str(data.get("trigger_pattern") or "").strip())[:240],
                        bias,
                        strip_dashes(str(data.get("rule_text") or "").strip())[:1000],
                        str(data.get("source_case_id") or "").strip()[:64],
                        now,
                        now,
                    ),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM learned_rules WHERE id = ?", (rid,)).fetchone()
                return self._row_to_rule(row)
            finally:
                conn.close()

    def get_rule(self, rule_id: str) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM learned_rules WHERE id = ?", (rule_id,)).fetchone()
                return self._row_to_rule(row) if row else None
            finally:
                conn.close()

    def list_rules(self, status: str = "", limit: int = 100) -> list[dict[str, Any]]:
        lim = max(1, min(200, int(limit or 100)))
        with self._lock:
            conn = self._connect()
            try:
                if status and status.upper() != "ALL":
                    rows = conn.execute(
                        "SELECT * FROM learned_rules WHERE status = ? ORDER BY updated_at DESC LIMIT ?",
                        (status.upper(), lim),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM learned_rules ORDER BY updated_at DESC LIMIT ?",
                        (lim,),
                    ).fetchall()
                return [self._row_to_rule(r) for r in rows]
            finally:
                conn.close()

    def update_rule(self, rule_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        now = utc_now()
        sets: list[str] = []
        vals: list[Any] = []
        if "status" in patch:
            sets.append("status = ?")
            vals.append(str(patch["status"]).upper())
        if "replay_report" in patch:
            sets.append("replay_report_json = ?")
            vals.append(json.dumps(patch["replay_report"] or {}))
        if "title" in patch:
            sets.append("title = ?")
            vals.append(strip_dashes(str(patch["title"] or "").strip())[:160])
        if "rule_text" in patch:
            sets.append("rule_text = ?")
            vals.append(strip_dashes(str(patch["rule_text"] or "").strip())[:1000])
        if not sets:
            return self.get_rule(rule_id)
        sets.append("updated_at = ?")
        vals.append(now)
        vals.append(rule_id)
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(f"UPDATE learned_rules SET {', '.join(sets)} WHERE id = ?", vals)
                if cur.rowcount == 0:
                    return None
                conn.commit()
                row = conn.execute("SELECT * FROM learned_rules WHERE id = ?", (rule_id,)).fetchone()
                return self._row_to_rule(row) if row else None
            finally:
                conn.close()

    def automations_kpis(self) -> dict[str, int]:
        with self._lock:
            conn = self._connect()
            try:
                active_rb = int(conn.execute("SELECT COUNT(*) FROM automation_runbooks WHERE enabled = 1").fetchone()[0])
                open_cases = int(conn.execute("SELECT COUNT(*) FROM investigation_cases WHERE status = 'OPEN'").fetchone()[0])
                staged_cases = int(conn.execute("SELECT COUNT(*) FROM investigation_cases WHERE status IN ('STAGED', 'APPROVED_STAGED')").fetchone()[0])
                quiet_no_reply = int(conn.execute("SELECT COUNT(*) FROM automation_pulses WHERE outcome = 'NO_REPLY'").fetchone()[0])
                return {
                    "active_runbooks": active_rb,
                    "open_dossiers": open_cases,
                    "staged_auto_replies": staged_cases,
                    "quiet_no_reply_filtered": quiet_no_reply,
                }
            finally:
                conn.close()

    # ------------------------------------------------------------------
    # Bounded CLI Agent Runs (v1.2)
    # ------------------------------------------------------------------
    @staticmethod
    def _row_to_cli_run(row: sqlite3.Row) -> dict[str, Any]:
        keys = set(row.keys())
        raw_files = row["diff_files_json"] if "diff_files_json" in keys else "[]"
        try:
            diff_files = json.loads(raw_files or "[]")
            if not isinstance(diff_files, list):
                diff_files = []
        except Exception:
            diff_files = []
        return {
            "id": str(row["id"]),
            "agent_id": str(row["agent_id"]),
            "workspace_slug": str(row["workspace_slug"] or ""),
            "profile": str(row["profile"] or "read_only"),
            "prompt": str(row["prompt"] or ""),
            "case_id": str(row["case_id"] or ""),
            "auto_wake": bool(row["auto_wake"]),
            "timeout_secs": int(row["timeout_secs"] or 90),
            "status": str(row["status"] or "QUEUED"),
            "exit_code": row["exit_code"],
            "stdout_excerpt": str(row["stdout_excerpt"] or ""),
            "stderr_excerpt": str(row["stderr_excerpt"] or ""),
            "diff_text": str(row["diff_text"] or ""),
            "diff_truncated": bool(row["diff_truncated"]),
            "diff_sha256": str(row["diff_sha256"] or "") if "diff_sha256" in keys else "",
            "diff_files": diff_files,
            "receipt_id": str(row["receipt_id"] or "") if "receipt_id" in keys else "",
            "summary": str(row["summary"] or ""),
            "error": str(row["error"] or ""),
            "started_at": str(row["started_at"] or ""),
            "finished_at": str(row["finished_at"] or ""),
            "elapsed_ms": int(row["elapsed_ms"] or 0),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }

    def create_cli_agent_run(self, data: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        rid = str(data.get("id") or "").strip() or f"RUN-{secrets.token_hex(4).upper()}"
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO cli_agent_runs (
                        id, agent_id, workspace_slug, profile, prompt, case_id,
                        auto_wake, timeout_secs, status, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rid,
                        str(data.get("agent_id") or "")[:64],
                        str(data.get("workspace_slug") or "")[:64],
                        str(data.get("profile") or "read_only")[:32],
                        strip_dashes(str(data.get("prompt") or ""))[:2000],
                        str(data.get("case_id") or "")[:64],
                        1 if data.get("auto_wake") else 0,
                        int(data.get("timeout_secs") or 90),
                        str(data.get("status") or "QUEUED").upper()[:24],
                        now,
                        now,
                    ),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM cli_agent_runs WHERE id = ?", (rid,)).fetchone()
                return self._row_to_cli_run(row)
            finally:
                conn.close()

    def get_cli_agent_run(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM cli_agent_runs WHERE id = ?", (run_id,)).fetchone()
                return self._row_to_cli_run(row) if row else None
            finally:
                conn.close()

    def list_cli_agent_runs(self, limit: int = 40) -> list[dict[str, Any]]:
        lim = max(1, min(200, int(limit or 40)))
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM cli_agent_runs ORDER BY created_at DESC LIMIT ?",
                    (lim,),
                ).fetchall()
                return [self._row_to_cli_run(r) for r in rows]
            finally:
                conn.close()

    def update_cli_agent_run(self, run_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        now = utc_now()
        allowed = {
            "status", "exit_code", "stdout_excerpt", "stderr_excerpt",
            "diff_text", "diff_truncated", "diff_sha256", "diff_files", "receipt_id",
            "summary", "error", "started_at", "finished_at", "elapsed_ms",
        }
        sets: list[str] = []
        vals: list[Any] = []
        for k, v in patch.items():
            if k not in allowed:
                continue
            if k == "diff_files":
                sets.append("diff_files_json = ?")
                vals.append(json.dumps(v if isinstance(v, list) else []))
                continue
            sets.append(f"{k} = ?")
            if k == "diff_truncated":
                vals.append(1 if v else 0)
            elif k in ("exit_code", "elapsed_ms"):
                vals.append(v)
            else:
                vals.append(strip_dashes(str(v or "")))
        if not sets:
            return self.get_cli_agent_run(run_id)
        sets.append("updated_at = ?")
        vals.append(now)
        vals.append(run_id)
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(f"UPDATE cli_agent_runs SET {', '.join(sets)} WHERE id = ?", vals)
                if cur.rowcount == 0:
                    return None
                conn.commit()
                row = conn.execute("SELECT * FROM cli_agent_runs WHERE id = ?", (run_id,)).fetchone()
                return self._row_to_cli_run(row) if row else None
            finally:
                conn.close()

    # ------------------------------------------------------------------
    # Canonical Fleet Job Receipts (R1-E + R6-A additive artifact metadata)
    # ------------------------------------------------------------------
    @staticmethod
    def _clean_artifact_name(raw: Any) -> str:
        name = _safe_media_path_value(raw)
        if not name:
            return ""
        if Path(name).suffix.lower() not in (".png", ".mp4"):
            return ""
        return name

    @staticmethod
    def _clean_artifact_sha256(raw: Any) -> str:
        s = str(raw or "").strip().lower()
        return s if (len(s) == 64 and all(c in "0123456789abcdef" for c in s)) else ""

    @staticmethod
    def _clean_artifact_mime(raw: Any) -> str:
        s = str(raw or "").strip().lower()
        return s if s in ("image/png", "video/mp4") else ""

    @staticmethod
    def _row_to_fleet_receipt(row: sqlite3.Row) -> dict[str, Any]:
        rid = str(row["id"])
        keys = set(row.keys())
        art_name = str(row["artifact_name"] or "") if "artifact_name" in keys else ""
        art_sha = str(row["artifact_sha256"] or "") if "artifact_sha256" in keys else ""
        art_mime = str(row["artifact_mime"] or "") if "artifact_mime" in keys else ""
        return {
            "receipt_id": rid,
            "id": rid,
            "status": str(row["status"] or "outcome_unknown"),
            "http_status": int(row["http_status"] or 0),
            "job_id": str(row["job_id"] or ""),
            "idempotency_key": str(row["idempotency_key"] or ""),
            "capability": str(row["capability"] or ""),
            "source": str(row["source"] or "cli_probe"),
            "run_id": str(row["run_id"] or ""),
            "reason_scrubbed": str(row["reason_scrubbed"] or ""),
            "output_excerpt": str(row["output_excerpt"] or ""),
            "artifact_name": art_name,
            "artifact_sha256": art_sha,
            "artifact_mime": art_mime,
            "artifact_url": f"/api/fleet/receipts/{rid}/artifact" if art_name else "",
            "last_checked_at": str(row["last_checked_at"] or ""),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }

    def create_fleet_receipt(self, data: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        rid = str(data.get("receipt_id") or data.get("id") or "").strip() or f"RCPT-{secrets.token_hex(4).upper()}"
        st = str(data.get("status") or "outcome_unknown").strip().lower()
        if st not in ("accepted", "rejected", "outcome_unknown"):
            st = "outcome_unknown"
        art_name = self._clean_artifact_name(data.get("artifact_name"))
        art_sha = self._clean_artifact_sha256(data.get("artifact_sha256"))
        art_mime = self._clean_artifact_mime(data.get("artifact_mime"))
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO fleet_receipts (
                        id, status, http_status, job_id, idempotency_key, capability,
                        source, run_id, reason_scrubbed, output_excerpt,
                        artifact_name, artifact_sha256, artifact_mime,
                        last_checked_at, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rid,
                        st,
                        int(data.get("http_status") or 0),
                        str(data.get("job_id") or "")[:96],
                        str(data.get("idempotency_key") or "")[:120],
                        str(data.get("capability") or "")[:96],
                        str(data.get("source") or "cli_probe")[:48],
                        str(data.get("run_id") or "")[:64],
                        strip_dashes(str(data.get("reason_scrubbed") or ""))[:280],
                        strip_dashes(str(data.get("output_excerpt") or ""))[:4000],
                        art_name,
                        art_sha,
                        art_mime,
                        str(data.get("last_checked_at") or "")[:40],
                        now,
                        now,
                    ),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM fleet_receipts WHERE id = ?", (rid,)).fetchone()
                return self._row_to_fleet_receipt(row)
            finally:
                conn.close()

    def get_fleet_receipt(self, receipt_id: str) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM fleet_receipts WHERE id = ?", (receipt_id,)).fetchone()
                return self._row_to_fleet_receipt(row) if row else None
            finally:
                conn.close()

    def list_fleet_receipts(self, limit: int = 40) -> list[dict[str, Any]]:
        lim = max(1, min(200, int(limit or 40)))
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM fleet_receipts ORDER BY created_at DESC LIMIT ?",
                    (lim,),
                ).fetchall()
                return [self._row_to_fleet_receipt(r) for r in rows]
            finally:
                conn.close()

    def update_fleet_receipt(self, receipt_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        now = utc_now()
        allowed = {
            "status", "http_status", "job_id", "reason_scrubbed", "output_excerpt",
            "artifact_name", "artifact_sha256", "artifact_mime", "last_checked_at",
        }
        sets: list[str] = []
        vals: list[Any] = []
        for k, v in patch.items():
            if k not in allowed:
                continue
            if k == "status":
                st = str(v or "outcome_unknown").strip().lower()
                if st not in ("accepted", "rejected", "outcome_unknown"):
                    continue
                sets.append("status = ?")
                vals.append(st)
            elif k == "http_status":
                sets.append("http_status = ?")
                vals.append(int(v or 0))
            elif k == "artifact_name":
                sets.append("artifact_name = ?")
                vals.append(self._clean_artifact_name(v))
            elif k == "artifact_sha256":
                sets.append("artifact_sha256 = ?")
                vals.append(self._clean_artifact_sha256(v))
            elif k == "artifact_mime":
                sets.append("artifact_mime = ?")
                vals.append(self._clean_artifact_mime(v))
            else:
                sets.append(f"{k} = ?")
                vals.append(strip_dashes(str(v or "")))
        if not sets:
            return self.get_fleet_receipt(receipt_id)
        sets.append("updated_at = ?")
        vals.append(now)
        vals.append(receipt_id)
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(f"UPDATE fleet_receipts SET {', '.join(sets)} WHERE id = ?", vals)
                if cur.rowcount == 0:
                    return None
                conn.commit()
                row = conn.execute("SELECT * FROM fleet_receipts WHERE id = ?", (receipt_id,)).fetchone()
                return self._row_to_fleet_receipt(row) if row else None
            finally:
                conn.close()

    # ------------------------------------------------------------------
    # Blinded Adversarial Councils (R2-B)
    # ------------------------------------------------------------------
    @staticmethod
    def _row_to_cli_council(row: sqlite3.Row) -> dict[str, Any]:
        def _loads(raw: Any, fallback: Any) -> Any:
            try:
                parsed = json.loads(raw or "")
                return parsed if isinstance(parsed, type(fallback)) else fallback
            except Exception:
                return fallback

        status = str(row["status"] or "QUEUED").upper()
        blind_map = _loads(row["blind_map_json"], {})
        return {
            "id": str(row["id"]),
            "workspace_slug": str(row["workspace_slug"] or ""),
            "prompt": str(row["prompt"] or ""),
            "case_id": str(row["case_id"] or ""),
            "timeout_secs": int(row["timeout_secs"] or 90),
            "status": status,
            "wave": int(row["wave"] or 1),
            "auto_execute": False,
            "luna_run_id": str(row["luna_run_id"] or ""),
            "astra_run_id": str(row["astra_run_id"] or ""),
            "blind_reveal": dict(blind_map) if status == "COMPLETED" else {},
            "proposals": _loads(row["proposals_json"], []),
            "arbiter": _loads(row["arbiter_json"], {}),
            "minority_dissent": _loads(row["minority_dissent_json"], {}),
            "digest_sha256": str(row["digest_sha256"] or ""),
            "summary": str(row["summary"] or ""),
            "error": str(row["error"] or ""),
            "started_at": str(row["started_at"] or ""),
            "finished_at": str(row["finished_at"] or ""),
            "elapsed_ms": int(row["elapsed_ms"] or 0),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }

    def create_cli_council(self, data: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        cid = str(data.get("id") or "").strip() or f"COUNCIL-{secrets.token_hex(4).upper()}"
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO cli_councils (
                        id, workspace_slug, prompt, case_id, timeout_secs,
                        status, wave, auto_execute, luna_run_id, astra_run_id,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)
                    """,
                    (
                        cid,
                        str(data.get("workspace_slug") or "")[:64],
                        strip_dashes(str(data.get("prompt") or ""))[:2000],
                        str(data.get("case_id") or "")[:64],
                        int(data.get("timeout_secs") or 90),
                        str(data.get("status") or "QUEUED").upper()[:24],
                        int(data.get("wave") or 1),
                        str(data.get("luna_run_id") or "")[:64],
                        str(data.get("astra_run_id") or "")[:64],
                        now,
                        now,
                    ),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM cli_councils WHERE id = ?", (cid,)).fetchone()
                return self._row_to_cli_council(row)
            finally:
                conn.close()

    def get_cli_council(self, council_id: str) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM cli_councils WHERE id = ?", (council_id,)).fetchone()
                return self._row_to_cli_council(row) if row else None
            finally:
                conn.close()

    def list_cli_councils(self, limit: int = 25) -> list[dict[str, Any]]:
        lim = max(1, min(100, int(limit or 25)))
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM cli_councils ORDER BY created_at DESC LIMIT ?",
                    (lim,),
                ).fetchall()
                return [self._row_to_cli_council(r) for r in rows]
            finally:
                conn.close()

    def update_cli_council(self, council_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        now = utc_now()
        json_map = {
            "blind_map": "blind_map_json",
            "proposals": "proposals_json",
            "arbiter": "arbiter_json",
            "minority_dissent": "minority_dissent_json",
        }
        scalar_allowed = {
            "status", "wave", "digest_sha256", "summary", "error",
            "started_at", "finished_at", "elapsed_ms",
        }
        sets: list[str] = []
        vals: list[Any] = []
        for k, v in patch.items():
            if k in json_map:
                sets.append(f"{json_map[k]} = ?")
                vals.append(json.dumps(v, sort_keys=True, ensure_ascii=False))
            elif k in scalar_allowed:
                sets.append(f"{k} = ?")
                if k in ("wave", "elapsed_ms"):
                    vals.append(int(v or 0))
                elif k == "status":
                    vals.append(str(v or "FAILED").upper()[:24])
                else:
                    vals.append(strip_dashes(str(v or "")))
        if not sets:
            return self.get_cli_council(council_id)
        sets.append("updated_at = ?")
        vals.append(now)
        vals.append(council_id)
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(f"UPDATE cli_councils SET {', '.join(sets)} WHERE id = ?", vals)
                if cur.rowcount == 0:
                    return None
                conn.commit()
                row = conn.execute("SELECT * FROM cli_councils WHERE id = ?", (council_id,)).fetchone()
                return self._row_to_cli_council(row) if row else None
            finally:
                conn.close()
