#!/usr/bin/env python3
"""Cavalier X Human-Paced Bridge & Read-Only MCP Server (127.0.0.1:5843).

- /mcp: Streamable HTTP JSON-RPC 2.0 MCP server for Nod (STRICTLY READ + STAGE ONLY).
  Nod can check status, gently fetch mentions or tweet comments, and stage drafts
  into Cavalier MFD Social tab. Nod can NEVER publish to X.
  Hunts tools file hardware prospects as new or watching only. They never enter a giveaway.
- /api/x/*: Localhost-only operator endpoints called by Cavalier MFD (Bearer auth).
  Enforces Newfoundland active hours, short burst caps, and circuit-breaker safety.
"""

from __future__ import annotations

import hmac
import json
import os
import re
import signal
import sys
import urllib.error
import urllib.request
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from ..core.config import (
    is_private_or_loopback_url,
    load_persona,
    persona_github_owner,
    persona_handle,
)
from ..core.metrics import MetricsLogger
from ..core.router import _parse_content_length, drain_request_body
from .chrome_driver import HumanChromeDriver, validate_x_status_url
from ..core.shaker import BurstGovernor, is_nl_awake, next_post_delta_secs
from .github_tools import (
    _gh_owner,
    github_audit_repo_checklist,
    github_generate_chart,
    github_get_issue,
    github_investigate_target,
    github_list_issues,
    github_list_repos,
    github_post_approved_comment,
    github_repo_overview,
    handoff_import_media,
    handoff_list,
    handoff_read,
)
from .hf_tools import hf_account_overview, hf_audit_model_card, hf_local_inventory
from .ops_tools import (
    arena_leaderboard,
    arena_list_runs,
    arena_list_suites,
    arena_status,
    arena_trigger_run,
    powerd_audit,
    powerd_mutate,
    powerd_status,
    projects_progress_report,
    read_mfd_halt_state,
    sanitize_text,
    update_cavalier_nod,
)

HOST = os.environ.get("CAVALIER_X_HOST", "127.0.0.1")
PORT = int(os.environ.get("CAVALIER_X_PORT", "5843"))
TOKEN_FILE = Path(os.environ.get("CAVALIER_X_TOKEN_FILE", os.environ.get("CAVALIER_X_TOKEN_FILE", "data/config/bridge.token")))
OPERATOR_TOKEN_FILE = Path(os.environ.get("CAVALIER_X_OPERATOR_TOKEN_FILE", os.environ.get("CAVALIER_X_OPERATOR_TOKEN_FILE", "data/config/operator.token")))
_SAFE_ITEM_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_SAFE_GOAL_ID_RE = re.compile(r"^[0-9]{1,18}$")

PRIVILEGED_PATHS = frozenset({
    "/api/x/publish",
    "/api/x/publish-thread",
    "/api/x/publish-reply-chain",
    "/api/x/publish-reply",
    "/api/x/circuit/reset",
    "/api/x/window-override",
    "/api/updates/run",
    "/api/github/comment",
})
MFD_URL = os.environ.get("CAVALIER_MFD_URL", "http://127.0.0.1:5845")

MCP_TOOLS = [
    {
        "name": "x_status",
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
        "description": "Check Cavalier X Bridge status, Newfoundland active window, Shaker cooldown, and Chrome login state.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "x_fetch_mentions",
        "description": "Gently fetch recent @operator mentions from X (respecting Newfoundland active hours and short burst caps) and push them into Cavalier MFD Social Inbox for Operator to read and reply.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": 15, "default": 10},
                "override_window": {"type": "boolean", "default": False, "description": "Set true only when Operator explicitly asks to fetch during Newfoundland sleeping hours."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "x_fetch_tweet_comments",
        "description": "Gently fetch comments/replies on a specific X post URL (respecting Newfoundland active hours and short burst caps) and place them into Cavalier MFD Social Inbox.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tweet_url": {"type": "string", "description": "Full https://x.com/<handle>/status/<id> URL"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 15, "default": 12},
                "override_window": {"type": "boolean", "default": False, "description": "Set true only when Operator explicitly asks to fetch during Newfoundland sleeping hours."},
            },
            "required": ["tweet_url"],
            "additionalProperties": False,
        },
    },
    {
        "name": "x_search_niche",
        "description": "Gently search X for fresh posts in one of Operator's homelab/AI niches (respecting Newfoundland active hours and short burst caps) and push candidates into Cavalier MFD 2 Social Scout (NEVER auto-replies).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "X search query string"},
                "niche_tag": {"type": "string", "description": "Short niche label e.g. Local Memory, Arc B70, Homelab 3060"},
                "mode": {"type": "string", "enum": ["top", "live"], "default": "top"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 15, "default": 10},
                "override_window": {"type": "boolean", "default": False, "description": "Set true only when Operator explicitly asks to search during Newfoundland sleeping hours."},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "x_window_override",
        "description": "Set or clear the temporary Shaker after-hours window override TTL (max 120 min via MCP) when Operator explicitly asks to work on X outside Newfoundland active hours. Enforces HALT (fail-closed), audit logging, and daily caps.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "enabled": {"type": "boolean", "description": "True to enable override TTL, False to clear immediately."},
                "minutes": {"type": "integer", "minimum": 5, "maximum": 120, "default": 60},
                "reason": {"type": "string", "description": "Short audit reason describing Operator's explicit request."},
            },
            "required": ["enabled"],
            "additionalProperties": False,
        },
    },
    {
        "name": "arena_status",
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
        "description": "Check GB Benchmark Arena health and fleet readiness (loopback 127.0.0.1:5855).",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "arena_list_suites",
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
        "description": "List available GB Benchmark Arena suites and model engines.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "arena_leaderboard",
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
        "description": "Fetch the GB Benchmark Arena leaderboard, optionally filtered by suite_id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "suite_id": {"type": "string", "description": "Optional suite ID filter"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "arena_list_runs",
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
        "description": "List recent GB Benchmark Arena runs or inspect a single run_id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "run_id": {"type": "string", "description": "Optional run ID to inspect"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "arena_trigger_run",
        "description": "Trigger a GB Benchmark Arena run via POST /v1/runs (respects MFD HALT).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "suite_id": {"type": "string"},
                "family": {"type": "string"},
                "gate_level": {"type": "integer", "minimum": 0, "maximum": 2, "default": 0},
                "slices": {"type": "integer", "minimum": 1, "maximum": 8, "default": 1},
                "allow_cloud": {"type": "boolean", "default": False},
                "dry_run": {"type": "boolean", "default": False},
                "skill_mode": {"type": "string", "enum": ["library", "pinned", "naked"], "default": "library"},
                "planner_model": {"type": "string"},
            },
            "required": ["suite_id", "family"],
            "additionalProperties": False,
        },
    },
    {
        "name": "projects_progress_report",
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
        "description": "Read active Streamline projects (with requirement stage counts) and recent sanitized progress reports from <handoff-dir>",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_limit": {"type": "integer", "minimum": 1, "maximum": 25, "default": 10},
                "report_limit": {"type": "integer", "minimum": 1, "maximum": 25, "default": 10},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "x_stage_social_draft",
        "description": "Save a draft X post or reply into Cavalier MFD Social tab as SAVED (never publishes automatically; Operator must review, accept, and queue in Shaker).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Draft post or reply text (zero em/en dashes)"},
                "reply_to_url": {"type": "string", "description": "Optional X post URL if replying"},
                "author_handle": {"type": "string", "description": "Optional handle being replied to"},
                "context_note": {"type": "string", "description": "Short context note for Operator"},
            },
            "required": ["text"],
            "additionalProperties": False,
        },
    },
    {
        "name": "social_list_studio_threads",
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
        "description": "List all saved unpublished X threads and standalone posts in Cavalier 2 Social -> Studio, grouped in order with exact item IDs, post copy, and attached 16:9 image filenames.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "social_list_scout",
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
        "description": "List ranked X Scout posts in Cavalier 2 Social -> Scout (best first) with item IDs, author handles, URLs, receipt angles, and current delta drafts.",
        "inputSchema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 30, "default": 15}},
            "additionalProperties": False,
        },
    },
    {
        "name": "social_create_post",
        "description": "Create a new post (or append a post to an existing Studio thread) inside Cavalier 2 Social -> Studio as SAVED (never auto-posts).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "thread_tag": {"type": "string", "description": "Thread tag e.g. 'Rise & Fall of Jev (5/5)' or standalone post title"},
                "title": {"type": "string", "description": "Short post label/hook note"},
                "text": {"type": "string", "description": "Full post copy (zero em/en dashes, Diffuser naming)"},
                "media_filename": {"type": "string", "description": "Optional filename already in Studio media dir"},
            },
            "required": ["thread_tag", "text"],
            "additionalProperties": False,
        },
    },
    {
        "name": "social_update_post",
        "description": "Update an existing Studio post or Scout draft in Cavalier 2 Social (rewrite text, title, thread tag, or attached 16:9 image) and optionally run Cava preflight + LAYA 140T check. Never auto-posts.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "item_id": {"type": "string", "description": "Social item ID e.g. SOC-485DFCEF"},
                "text": {"type": "string", "description": "Updated post or reply copy (zero em/en dashes)"},
                "title": {"type": "string", "description": "Optional updated post title/note"},
                "thread_tag": {"type": "string", "description": "Optional updated thread tag"},
                "media_filename": {"type": "string", "description": "Optional 16:9 image filename from Studio media dir (or empty string to clear)"},
            },
            "required": ["item_id", "text"],
            "additionalProperties": False,
        },
    },
    {
        "name": "social_reorder_thread",
        "description": "Atomically reorder posts inside a Studio thread (e.g. make Post 4 the #1 opener). Pass thread_key (base name without '(1/4)') and ordered_ids list.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "thread_key": {"type": "string", "description": "Base thread name e.g. 'Rise & Fall of Jev'"},
                "ordered_ids": {"type": "array", "items": {"type": "string"}, "description": "Post IDs in desired 1..N order"},
            },
            "required": ["thread_key", "ordered_ids"],
            "additionalProperties": False,
        },
    },
    {
        "name": "social_generate_slide",
        "description": "Render a branded 3200x1800 16:9 Operator slide PNG via build_charts.py (benchmark-chart-style + Operator-brand-theme) from a Studio post's copy and attach it directly to that post.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "item_id": {"type": "string", "description": "Studio post ID e.g. SOC-485DFCEF"},
                "hint": {"type": "string", "description": "Optional guidance for chart type or numbers to highlight"},
            },
            "required": ["item_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "social_check_already_posted",
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
        "description": "Check whether draft text matches anything already posted live on @operator before proposing a post or thread.",
        "inputSchema": {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
            "additionalProperties": False,
        },
    },
    {
        "name": "social_archive_items",
        "description": "Archive specific Cavalier Social items by ID (SOC-...) from Scout, Inbox, or Studio drafts when the owner asks to dismiss or clear handled items. Never touches X directly.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "ids": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 60},
            },
            "required": ["ids"],
            "additionalProperties": False,
        },
    },
    {
        "name": "social_clear_scout",
        "description": "Clear (archive) all pending items in Cavalier 2 Social -> Scout (or Inbox) when the owner says the wave is already handled. Never deletes shipped history or touches X.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "bucket": {"type": "string", "enum": ["scout", "inbox"], "default": "scout"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "homelab_fleet_status",
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
        "description": "Inspect live Diffuser GPU fleet workers (Echo RTX 3060 12GB, Warp RTX 2070 8GB, A15 RTX 4060, NUC CPU, Colab L4/G4, Columbus RunPod) with live status, accepting state, capabilities, and nvidia-smi VRAM telemetry.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "homelab_diffuser_jobs",
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
        "description": "List recent Diffuser fleet jobs with status, target worker, capability, and elapsed duration.",
        "inputSchema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 25, "default": 10}},
            "additionalProperties": False,
        },
    },
    {
        "name": "homelab_diffuser_dispatch",
        "description": "Submit a safe local Diffuser job to Echo, Warp, A15, or NUC (supports gen.image.sdxl/v1, audio.tts.kokoro/v1, voice.tts.qwen/v1, gpu.service.control/v1, tool.a15.gpu-probe/v1). Cloud paid/Colab/RunPod capabilities are blocked here for safety.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "capability": {"type": "string", "description": "Local Diffuser capability e.g. gpu.service.control/v1, gen.image.sdxl/v1, audio.tts.kokoro/v1"},
                "input": {"type": "object", "description": "Capability input JSON object"},
                "worker_id": {"type": "string", "description": "Optional specific worker e.g. echo-rtx3060-01 or warp-rtx2070-01"},
            },
            "required": ["capability", "input"],
            "additionalProperties": False,
        },
    },
    {
        "name": "homelab_n8n_status",
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
        "description": "Check live self-hosted n8n automation server health (https://n8n.thaladex.app -> 127.0.0.1:5678) and list configured n8n workflows and active status.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "homelab_services_health",
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
        "description": "Check live systemd health of all core NUC homelab services (Diffuser, OpenAI Gateway, Nod, Cavalier MFD, X Bridge, LAYA 140T, Thaladex Bridge, n8n, Beacon, Streamline).",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "github_list_repos",
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
        "description": "List Operator GitHub repositories with visibility, descriptions, stars, forks, language, and last updated timestamps.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "visibility": {"type": "string", "enum": ["all", "public", "private"], "default": "all"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 25},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "github_repo_overview",
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
        "description": "Inspect a Operator GitHub repository: About description, topics, stars, open issues, open PRs, latest release, and recent commits.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo": {"type": "string", "description": "Repository name e.g. Thaladex, Diffuser, Streamline, Beacon, Columbus"},
            },
            "required": ["repo"],
            "additionalProperties": False,
        },
    },
    {
        "name": "github_list_issues",
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
        "description": "List GitHub issues or pull requests on a Operator repository.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo": {"type": "string", "description": "Repository name e.g. Thaladex or Diffuser"},
                "kind": {"type": "string", "enum": ["issue", "pr"], "default": "issue"},
                "state": {"type": "string", "enum": ["open", "closed", "all"], "default": "open"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 25, "default": 15},
            },
            "required": ["repo"],
            "additionalProperties": False,
        },
    },
    {
        "name": "github_get_issue",
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
        "description": "Read the full body, labels, and recent comments of a GitHub issue or pull request on a Operator repository.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo": {"type": "string", "description": "Repository name e.g. Thaladex or Diffuser"},
                "number": {"type": "integer", "minimum": 1},
                "kind": {"type": "string", "enum": ["issue", "pr"], "default": "issue"},
            },
            "required": ["repo", "number"],
            "additionalProperties": False,
        },
    },
    {
        "name": "github_audit_repo_checklist",
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
        "description": "Audit a Operator GitHub repository live against github-repo-design rules (About metadata, topics, README/HOW-IT-WORKS/DESIGN/AUDIT/LICENSE/NOTICE/docs/SECURITY.md, local docs/badges & docs/assets, root clutter, zero em/en dashes, zero Built-with-AI/Diffuser strings).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo": {"type": "string", "description": "Repository name e.g. Thaladex, Diffuser, Streamline"},
            },
            "required": ["repo"],
            "additionalProperties": False,
        },
    },
    {
        "name": "github_triage_to_comms",
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False},
        "description": "Stage a drafted GitHub issue or PR reply into Cavalier MFD 1 Comms for owner approval. NEVER posts directly to GitHub; the owner clicks Approve in 1 Comms to send.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo": {"type": "string", "description": "Repository name e.g. Thaladex"},
                "number": {"type": "integer", "minimum": 1, "description": "Issue or PR number"},
                "kind": {"type": "string", "enum": ["issue", "pr"], "default": "issue"},
                "author_handle": {"type": "string", "description": "GitHub username of the issue/PR author"},
                "source_summary": {"type": "string", "description": "Short summary of the issue or PR title and question"},
                "draft_text": {"type": "string", "description": "Drafted reply in Operator voice (zero em/en dashes, zero Built-with-AI)"},
            },
            "required": ["repo", "number", "source_summary", "draft_text"],
            "additionalProperties": False,
        },
    },
    {
        "name": "hf_account_overview",
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
        "description": "Read-only Hugging Face Hub overview for the Operator account: published models, datasets and spaces with downloads, likes and last modified. Reports auth_mode (public_read_only or token_connected) and never returns any token.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "owner": {"type": "string", "description": "Hub owner, defaults to Operator"},
                "refresh": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "hf_local_inventory",
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
        "description": "Read-only inventory of local distilled model exports (OpenVINO IR / ONNX / Safetensors, size, model card present) and the local Hugging Face Hub cache (repo IDs, size, snapshots). Returns safe names only, never host paths.",
        "inputSchema": {
            "type": "object",
            "properties": {"refresh": {"type": "boolean", "default": False}},
            "additionalProperties": False,
        },
    },
    {
        "name": "hf_audit_model_card",
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
        "description": "Audit one local distilled export's model card before publishing: README.md, YAML frontmatter (license, tags), zero em/en dashes, zero banned phrases, zero LAN IPs, secrets or host paths, plus config / tokenizer / weights completeness. Read-only.",
        "inputSchema": {
            "type": "object",
            "properties": {"target": {"type": "string", "description": "Export directory name, e.g. thaladex-rerank-nano-v4"}},
            "required": ["target"],
            "additionalProperties": False,
        },
    },
    {
        "name": "github_generate_chart",
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False},
        "description": "Render crisp 16:9 Operator benchmark chart PNG(s) from a JSON data spec using build_charts.py (bars, standing, standing_grouped, paired, decision), verify <= 0.5% bar-length proportionality error, strip EXIF metadata, and save into Studio media ready for social_update_post.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "spec": {
                    "type": "object",
                    "description": "Chart data object with 'meta' ({frame_label, footer}) and 'frames' array (each frame has id, type, kicker, title, subtitle, axis/groups/cards/mascot). Read benchmark-chart-style skill first.",
                },
                "prefix": {"type": "string", "description": "Optional filename slug prefix e.g. thaladex-recall"},
            },
            "required": ["spec"],
            "additionalProperties": False,
        },
    },
    {
        "name": "handoff_list",
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
        "description": "List files and folders inside <handoff-dir> (or a subdirectory inside it) on the NUC.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "subdir": {"type": "string", "description": "Optional subdirectory path inside <handoff-dir> e.g. thaladex-v03-assets-20261129", "default": ""},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "handoff_read",
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
        "description": "Read a markdown, text, or JSON file inside <handoff-dir> on the NUC (no shell or Docker needed).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "rel_path": {"type": "string", "description": "Path inside <handoff-dir> e.g. thaladex-v03-assets-20261129/THALADEX-X-LAUNCH-THREAD-20261201.md"},
                "max_chars": {"type": "integer", "minimum": 500, "maximum": 64000, "default": 32000},
            },
            "required": ["rel_path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "handoff_import_media",
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True},
        "description": "Copy an image (PNG/JPG/WEBP) from <handoff-dir> directly into Studio media, strip EXIF metadata, and return the exact media filename ready for social_update_post.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "rel_path": {"type": "string", "description": "Image path inside <handoff-dir> e.g. thaladex-v03-assets-20261129/x-thaladex-v033-accuracy.png"},
                "target_name": {"type": "string", "description": "Optional clean filename override (defaults to source basename)"},
            },
            "required": ["rel_path"],
            "additionalProperties": False,
        },
    },
    # v41 REQ-31: Live HUD Director. Strictly presentational for the owner's eyes: these tools can
    # only choose what the Cavalier MFD glass stage shows. They never approve, queue, publish,
    # trigger n8n or touch HALT.
    {
        "name": "hud_present",
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True},
        "description": "Direct the owner's Cavalier MFD glass HUD to a surface (stage, social, studio, fleet, apps, memory, deck, chat) and/or switch the right Context Wing (studio, approvals, telemetry, apps). Presentational only: never approves or posts anything. The owner sees a 'Cavalier directed' ribbon with a 1-click Return.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "surface": {"type": "string", "enum": ["", "stage", "social", "studio", "fleet", "apps", "memory", "deck", "chat"], "description": "Workspace to bring forward (empty to only switch the wing)"},
                "subtab": {"type": "string", "enum": ["", "inbox", "scout", "studio", "queue", "shipped"], "description": "Optional Social sub-tab when surface is social"},
                "wing_tab": {"type": "string", "enum": ["", "studio", "approvals", "telemetry", "apps"], "description": "Optional right Context Wing section on the Holo Stage"},
                "reason": {"type": "string", "maxLength": 140, "description": "Short human reason shown in the intent ribbon"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "hud_focus_node",
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True},
        "description": "Focus the 3D Holographic Compass Table (and 3D Fleet view) onto one live fleet node with a gold and cyan target reticle, and sync the Telemetry wing. Presentational only.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_id": {"type": "string", "enum": ["echo", "nuc", "a15", "colab", "columbus"]},
                "reason": {"type": "string", "maxLength": 140, "description": "Short human reason shown in the intent ribbon"},
            },
            "required": ["node_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "hud_show_card",
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False},
        "description": "Project a clean optical glass visual card onto the owner's Cavalier MFD stage, composed for human eyes: a short title, a concise summary, up to 6 big metric tiles and/or up to 6 structured rows (kind 'compare' splits rows into two columns). Use only real, verified numbers. Presentational only: no buttons that approve or post. Strings are sanitized server-side (no addresses, ports, paths or secrets).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "maxLength": 80},
                "kind": {"type": "string", "enum": ["brief", "telemetry", "compare", "decision", "spotlight"], "default": "brief"},
                "summary": {"type": "string", "maxLength": 360},
                "metrics": {
                    "type": "array", "maxItems": 6,
                    "items": {
                        "type": "object",
                        "properties": {
                            "label": {"type": "string", "maxLength": 28},
                            "value": {"type": ["string", "number"]},
                            "unit": {"type": "string", "maxLength": 10},
                            "tone": {"type": "string", "enum": ["cyan", "emerald", "amber", "rose"]},
                        },
                        "required": ["label", "value"],
                        "additionalProperties": False,
                    },
                },
                "items": {
                    "type": "array", "maxItems": 6,
                    "items": {
                        "type": "object",
                        "properties": {
                            "label": {"type": "string", "maxLength": 48},
                            "detail": {"type": "string", "maxLength": 160},
                            "badge": {"type": "string", "maxLength": 18},
                        },
                        "required": ["label"],
                        "additionalProperties": False,
                    },
                },
                "action_hint": {"type": "string", "maxLength": 140, "description": "Quiet footer hint of what the owner might do next (text only)"},
                "reason": {"type": "string", "maxLength": 140},
            },
            "required": ["title", "kind", "summary"],
            "additionalProperties": False,
        },
    },
    {
        "name": "hud_show_media",
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True},
        "description": "Open an existing image from Studio media in Cavalier MFD's frosted 16:9 Media Lightbox with a caption. Bare filename only; the file must already exist. Presentational only.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "filename": {"type": "string", "maxLength": 128, "description": "Bare media filename e.g. fleet-vram-chart.png"},
                "caption": {"type": "string", "maxLength": 160},
                "reason": {"type": "string", "maxLength": 140},
            },
            "required": ["filename"],
            "additionalProperties": False,
        },
    },
    {
        "name": "hud_clear",
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True},
        "description": "Gently release Cavalier's HUD focus and return the owner's glass stage to calm ambient idle.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "hunts_list_opportunities",
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
        "description": "List hardware hunt prospects tracked in Cavalier MFD, including status and counts. Research tracking only. Never enter a giveaway from this tool.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "hunts_upsert_opportunity",
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True},
        "description": "File or update a hardware hunt prospect in Cavalier MFD. Status is restricted to new or watching. Reuse slug when the prospect is already tracked. This never submits a form, enters a giveaway, or marks a prospect entered or won.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "slug": {"type": "string", "maxLength": 80, "description": "Stable id such as amd-lemonade-challenge. Omit to derive one from the title."},
                "title": {"type": "string", "maxLength": 180},
                "category": {"type": "string", "enum": ["challenge", "giveaway", "grant", "watch"]},
                "prize": {"type": "string", "maxLength": 240},
                "deadline_nst": {"type": "string", "maxLength": 160, "description": "Deadline in America/St_Johns, or a short open-ended note."},
                "eligibility": {"type": "string", "maxLength": 400},
                "official_url": {"type": "string", "maxLength": 500, "description": "https:// official page, or empty when none is published."},
                "rules_url": {"type": "string", "maxLength": 500, "description": "https:// official rules, or empty."},
                "rules_verified": {"type": "boolean"},
                "identity_track": {"type": "string", "enum": ["personal", "public_persona"]},
                "status": {"type": "string", "enum": ["new", "watching"]},
                "blocker": {"type": "string", "maxLength": 500},
                "next_step": {"type": "string", "maxLength": 500},
                "niche_fit": {"type": "string", "maxLength": 400},
                "source_query": {"type": "string", "maxLength": 300},
            },
            "required": ["title"],
            "additionalProperties": False,
        },
    },
]


# v46 B70 context diet. Compact mode lists only these six facades. tools/call still
# accepts every legacy name in both modes, and each facade action delegates to the
# existing handler. Schemas stay short on purpose.
COMPACT_TOOLS = [
    {
        "name": "cavalier_hud",
        "description": "Direct the owner glass HUD. action: present, focus_node, show_card, show_media, clear. Presentational only.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["present", "focus_node", "show_card", "show_media", "clear"]},
                "title": {"type": "string", "description": "Card title (for show_card, required, max 80 chars)"},
                "kind": {"type": "string", "enum": ["brief", "telemetry", "compare", "decision", "spotlight"], "description": "Card style (for show_card)"},
                "summary": {"type": "string", "description": "Short card summary (for show_card, max 360 chars)"},
                "metrics": {"type": "array", "description": "Up to 6 metric tiles [{label, value, unit, tone}] (for show_card)"},
                "items": {"type": "array", "description": "Up to 6 structured rows [{label, value, detail}] (for show_card)"},
                "node": {"type": "string", "description": "Node name (for focus_node)"},
                "filename": {"type": "string", "description": "Media filename (for show_media)"},
                "caption": {"type": "string", "description": "Media caption (for show_media)"},
                "reason": {"type": "string", "description": "Short reason"},
            },
            "required": ["action"],
            "additionalProperties": True,
        },
    },
    {
        "name": "cavalier_social",
        "description": "X and Studio. action: status, fetch_mentions, fetch_comments, search_niche, window_override, stage_draft, stage_article, studio_list, scout_list, create_post, update_post, reorder_thread, generate_slide, check_duplicate, archive_items, clear_scout, metrics_snapshot, metrics_history, metrics_summary. Never publishes.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": [
                    "status", "fetch_mentions", "fetch_comments", "search_niche", "window_override", "stage_draft", "stage_article",
                    "studio_list", "scout_list", "create_post", "update_post", "reorder_thread",
                    "generate_slide", "check_duplicate", "archive_items", "clear_scout",
                    "metrics_snapshot", "metrics_history", "metrics_summary",
                ]},
                "enabled": {"type": "boolean", "description": "For window_override: True to enable after-hours TTL, False to clear immediately."},
                "minutes": {"type": "integer", "minimum": 5, "maximum": 120, "description": "For window_override: exact TTL duration in minutes (5..120, e.g. 30)."},
                "reason": {"type": "string", "description": "For window_override: short audit reason."},
                "text": {"type": "string", "description": "For stage_draft/create_post/update_post: non-empty draft post or reply text (zero em/en dashes)."},
                "author_handle": {"type": "string", "description": "For stage_draft: target handle being replied to (e.g. @peer_example)."},
                "reply_to_url": {"type": "string", "description": "For stage_draft: optional X post URL if replying."},
                "context_note": {"type": "string", "description": "For stage_draft: short context note for Operator."},
            },
            "required": ["action"],
            "additionalProperties": True,
        },
    },
    {
        "name": "cavalier_code",
        "description": "GitHub and Hugging Face. action: gh_repos, gh_overview, gh_issues, gh_issue, gh_audit, gh_triage, gh_chart, hf_overview, hf_local, hf_audit. Read-only except triage into Comms and chart render.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": [
                    "gh_repos", "gh_overview", "gh_issues", "gh_issue", "gh_audit",
                    "gh_triage", "gh_chart", "hf_overview", "hf_local", "hf_audit",
                ]},
            },
            "required": ["action"],
            "additionalProperties": True,
        },
    },
    {
        "name": "cavalier_fleet",
        "description": "Homelab fleet, Wake-on-LAN power, CLI agents, and project progress. Read actions: status, jobs, n8n, health, updates, progress_report, power_status, power_audit, cli_catalog, cli_runs, cli_run_get. Active/operator actions: dispatch, power_wake, power_lease, power_unpin, power_sleep, cli_dispatch, cli_cancel. Never exposes cold-shutdown.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "status",
                        "jobs",
                        "dispatch",
                        "n8n",
                        "health",
                        "updates",
                        "progress_report",
                        "power_status",
                        "power_audit",
                        "cli_catalog",
                        "cli_runs",
                        "cli_run_get",
                        "power_wake",
                        "power_lease",
                        "power_unpin",
                        "power_sleep",
                        "cli_dispatch",
                        "cli_cancel",
                    ],
                },
                "node": {"type": "string"},
                "reason": {"type": "string"},
                "mins": {"type": "integer"},
                "lease_mins": {"type": "integer"},
                "agent_id": {"type": "string"},
                "workspace_slug": {"type": "string"},
                "prompt": {"type": "string"},
                "profile": {"type": "string"},
                "run_id": {"type": "string"},
                "case_id": {"type": "string"},
                "auto_wake": {"type": "boolean"},
                "timeout_secs": {"type": "integer"},
            },
            "required": ["action"],
            "additionalProperties": True,
        },
    },
    {
        "name": "cavalier_arena",
        "description": "GB Benchmark Arena (loopback 127.0.0.1:5855). action: status, suites, leaderboard, runs, trigger_run. trigger_run respects MFD HALT.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["status", "suites", "leaderboard", "runs", "trigger_run"]},
            },
            "required": ["action"],
            "additionalProperties": True,
        },
    },
    {
        "name": "cavalier_hunts",
        "description": "Hardware hunt board. action: list, upsert. Upsert files a prospect as new or watching only. Never enters a giveaway.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "upsert"]},
            },
            "required": ["action"],
            "additionalProperties": True,
        },
    },
    {
        "name": "cavalier_focus",
        "description": "Focus Keeper on Cavalier MFD. action: summary, add_goal, complete_goal. Reads the 6-rule board and files or completes a daily goal.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["summary", "add_goal", "complete_goal"]},
                "title": {"type": "string"},
                "project_id": {"type": "string"},
                "id": {"type": "integer"},
            },
            "required": ["action"],
            "additionalProperties": False,
        },
    },
    {
        "name": "cavalier_automations",
        "description": "Living dossiers, GitHub heartbeats, and replay-gated learned rules. Read actions: list_runbooks, list_cases, get_case, list_rules. Active/staging actions: investigate, pulse_runbook, stage_case_reply, distill_rule, replay_rule. Never publishes live without operator approval.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "list_runbooks",
                        "list_cases",
                        "get_case",
                        "list_rules",
                        "investigate",
                        "pulse_runbook",
                        "stage_case_reply",
                        "distill_rule",
                        "replay_rule",
                    ],
                },
                "case_id": {"type": "string"},
                "rule_id": {"type": "string"},
                "runbook_id": {"type": "string"},
                "target_url": {"type": "string"},
                "repo": {"type": "string"},
                "number": {"type": "integer"},
                "kind": {"type": "string"},
                "prompt": {"type": "string"},
                "draft_text": {"type": "string"},
                "dry_run": {"type": "boolean"},
                "status": {"type": "string"},
                "target_kind": {"type": "string"},
                "title": {"type": "string"},
                "trigger_pattern": {"type": "string"},
                "rule_text": {"type": "string"},
            },
            "required": ["action"],
            "additionalProperties": True,
        },
    },
]

_FACADE_ACTIONS = {
    "cavalier_hud": {
        "present": "hud_present",
        "focus_node": "hud_focus_node",
        "show_card": "hud_show_card",
        "show_media": "hud_show_media",
        "clear": "hud_clear",
    },
    "cavalier_social": {
        "status": "x_status",
        "fetch_mentions": "x_fetch_mentions",
        "fetch_comments": "x_fetch_tweet_comments",
        "search_niche": "x_search_niche",
        "window_override": "x_window_override",
        "stage_draft": "x_stage_social_draft",
        "stage_article": "x_stage_article",
        "studio_list": "social_list_studio_threads",
        "scout_list": "social_list_scout",
        "create_post": "social_create_post",
        "update_post": "social_update_post",
        "reorder_thread": "social_reorder_thread",
        "generate_slide": "social_generate_slide",
        "check_duplicate": "social_check_already_posted",
        "archive_items": "social_archive_items",
        "clear_scout": "social_clear_scout",
        "metrics_snapshot": "metrics_snapshot",
        "metrics_history": "metrics_history",
        "metrics_summary": "metrics_summary",
    },
    "cavalier_code": {
        "gh_repos": "github_list_repos",
        "gh_overview": "github_repo_overview",
        "gh_issues": "github_list_issues",
        "gh_issue": "github_get_issue",
        "gh_audit": "github_audit_repo_checklist",
        "gh_triage": "github_triage_to_comms",
        "gh_chart": "github_generate_chart",
        "hf_overview": "hf_account_overview",
        "hf_local": "hf_local_inventory",
        "hf_audit": "hf_audit_model_card",
    },
    "cavalier_fleet": {
        "status": "homelab_fleet_status",
        "jobs": "homelab_diffuser_jobs",
        "dispatch": "homelab_diffuser_dispatch",
        "n8n": "homelab_n8n_status",
        "health": "homelab_services_health",
        "updates": "__mfd_updates__",
        "progress_report": "projects_progress_report",
        "power_status": "__fleet_power_status__",
        "power_audit": "__fleet_power_audit__",
        "cli_catalog": "__fleet_cli_catalog__",
        "cli_runs": "__fleet_cli_runs__",
        "cli_run_get": "__fleet_cli_run_get__",
        "power_wake": "__fleet_power_wake__",
        "power_lease": "__fleet_power_lease__",
        "power_unpin": "__fleet_power_unpin__",
        "power_sleep": "__fleet_power_sleep__",
        "cli_dispatch": "__fleet_cli_dispatch__",
        "cli_cancel": "__fleet_cli_cancel__",
    },
    "cavalier_arena": {
        "status": "arena_status",
        "suites": "arena_list_suites",
        "leaderboard": "arena_leaderboard",
        "runs": "arena_list_runs",
        "trigger_run": "arena_trigger_run",
    },
    "cavalier_hunts": {
        "list": "hunts_list_opportunities",
        "upsert": "hunts_upsert_opportunity",
    },
    "cavalier_focus": {
        "summary": "__focus_summary__",
        "add_goal": "__focus_add__",
        "complete_goal": "__focus_complete__",
    },
    "cavalier_automations": {
        "list_runbooks": "__auto_list_runbooks__",
        "list_cases": "__auto_list_cases__",
        "get_case": "__auto_get_case__",
        "list_rules": "__auto_list_rules__",
        "investigate": "__auto_investigate__",
        "pulse_runbook": "__auto_pulse_runbook__",
        "stage_case_reply": "__auto_stage_case_reply__",
        "distill_rule": "__auto_distill_rule__",
        "replay_rule": "__auto_replay_rule__",
    },
}

SAFE_UPDATE_CMDS = {
    "claude": [os.environ.get("CAVALIER_CLAUDE_BIN", "claude"), "update"],
    "cursor-agent": [os.environ.get("CAVALIER_CURSOR_BIN", "cursor-agent"), "update"],
    "grok": [os.environ.get("CAVALIER_GROK_BIN", "grok"), "update"],
}
_GROK_FALLBACK = os.environ.get("CAVALIER_GROK_ALT_BIN", "grok")


def mcp_mode() -> str:
    mode = os.environ.get("CAVALIER_MCP_MODE", "compact").strip().lower()
    return mode if mode in ("compact", "legacy") else "compact"


def listed_mcp_tools() -> list[dict[str, Any]]:
    if mcp_mode() == "legacy":
        return COMPACT_TOOLS + MCP_TOOLS
    return COMPACT_TOOLS


def resolve_mcp_call(tname: str, args: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
    """Map a facade call onto an existing tool name. None means the action is not known."""
    table = _FACADE_ACTIONS.get(tname)
    if table is None:
        return tname, args
    raw_action = args.get("action")
    if not isinstance(raw_action, str):
        return None
    action = raw_action.strip()
    if not action:
        return None
    legacy = table.get(action)
    if not legacy:
        return None
    return legacy, args


_SAFE_AUTO_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _automations_mcp(action: str, args: dict[str, Any]) -> dict[str, Any]:
    if action == "list_runbooks":
        code, data = _get_mfd_internal("/api/automations/overview")
        if code == 200 and isinstance(data, dict):
            return {"ok": True, "runbooks": data.get("runbooks") or [], "kpis": data.get("kpis") or {}}
    elif action == "list_cases":
        qs_parts: list[str] = []
        st = str(args.get("status") or "").strip()
        tk = str(args.get("target_kind") or "").strip()
        if st:
            qs_parts.append("status=" + urllib.parse.quote(st))
        if tk:
            qs_parts.append("target_kind=" + urllib.parse.quote(tk))
        suffix = ("?" + "&".join(qs_parts)) if qs_parts else ""
        code, data = _get_mfd_internal(f"/api/automations/cases{suffix}")
        if code == 200 and isinstance(data, dict):
            return data if "ok" in data else {"ok": True, **data}
    elif action == "get_case":
        cid = str(args.get("case_id") or args.get("id") or "").strip()
        if not _SAFE_AUTO_ID_RE.match(cid):
            return {"ok": False, "error": "invalid_case_id"}
        code, data = _get_mfd_internal(f"/api/automations/cases/{cid}")
        if code == 200 and isinstance(data, dict):
            return data if "ok" in data else {"ok": True, **data}
    elif action == "list_rules":
        code, data = _get_mfd_internal("/api/automations/overview")
        if code == 200 and isinstance(data, dict):
            return {"ok": True, "rules": data.get("rules") or []}
    elif action == "investigate":
        payload = {
            "target_url": str(args.get("target_url") or "").strip(),
            "repo": str(args.get("repo") or "").strip(),
            "number": args.get("number"),
            "kind": str(args.get("kind") or "issue").strip(),
            "prompt": str(args.get("prompt") or "").strip(),
            "mode": str(args.get("mode") or "investigate").strip(),
            "runbook_id": str(args.get("runbook_id") or "").strip(),
        }
        code, data = _post_mfd_internal("/api/automations/investigate", payload, timeout=50.0)
        if code in (200, 201) and isinstance(data, dict):
            return data if "ok" in data else {"ok": True, **data}
    elif action == "pulse_runbook":
        payload = {
            "runbook_id": str(args.get("runbook_id") or "").strip() or None,
            "dry_run": bool(args.get("dry_run", True)),
            "max_items": bounded_int(args.get("max_items"), 5, 1, 20),
        }
        code, data = _post_mfd_internal("/api/automations/pulse", payload, timeout=30.0)
        if code == 200 and isinstance(data, dict):
            return data if "ok" in data else {"ok": True, **data}
    elif action == "stage_case_reply":
        cid = str(args.get("case_id") or args.get("id") or "").strip()
        if not _SAFE_AUTO_ID_RE.match(cid):
            return {"ok": False, "error": "invalid_case_id"}
        payload: dict[str, Any] = {}
        if "draft_text" in args:
            payload["draft_text"] = str(args.get("draft_text") or "")
        code, data = _post_mfd_internal(f"/api/automations/cases/{cid}/stage", payload)
        if code == 200 and isinstance(data, dict):
            return data if "ok" in data else {"ok": True, **data}
    elif action == "distill_rule":
        payload = {
            "case_id": str(args.get("case_id") or "").strip(),
            "title": str(args.get("title") or "").strip(),
            "scope": str(args.get("scope") or "all").strip(),
            "trigger_pattern": str(args.get("trigger_pattern") or "").strip(),
            "action_bias": str(args.get("action_bias") or "NO_REPLY_STAY_SILENT").strip(),
            "rule_text": str(args.get("rule_text") or "").strip(),
        }
        code, data = _post_mfd_internal("/api/automations/rules/distill", payload)
        if code in (200, 201) and isinstance(data, dict):
            return data if "ok" in data else {"ok": True, **data}
    elif action == "replay_rule":
        rid = str(args.get("rule_id") or args.get("id") or "").strip()
        if not _SAFE_AUTO_ID_RE.match(rid):
            return {"ok": False, "error": "invalid_rule_id"}
        code, data = _post_mfd_internal(f"/api/automations/rules/{rid}/replay", {})
        if code == 200 and isinstance(data, dict):
            return data if "ok" in data else {"ok": True, **data}
    else:
        return {"ok": False, "error": "unknown_action", "message": "Action is not part of this tool."}
    err = data.get("error") if isinstance(data, dict) else "mfd_unreachable"
    return {"ok": False, "http_status": code, "error": err, "detail": data if isinstance(data, dict) else {}}


def _focus_mcp(action: str, args: dict[str, Any]) -> dict[str, Any]:
    if action == "summary":
        code, data = _get_mfd_internal("/api/focus")
    elif action == "add_goal":
        code, data = _post_mfd_internal("/api/focus/goals", {
            "title": str(args.get("title") or ""),
            "project_id": str(args.get("project_id") or ""),
        })
    elif action == "complete_goal":
        gid = str(args.get("id") or args.get("goal_id") or "").strip()
        if not _SAFE_GOAL_ID_RE.match(gid):
            return {"ok": False, "error": "invalid_goal", "message": "complete_goal needs a numeric ASCII id."}
        code, data = _post_mfd_internal(f"/api/focus/goals/{gid}/update", {"status": "done"})
    else:
        return {"ok": False, "error": "unknown_action", "message": "Action is not part of this tool."}
    if isinstance(data, dict) and code == 200:
        return data if "ok" in data else {"ok": True, **data}
    err = data.get("error") if isinstance(data, dict) else "mfd_unreachable"
    return {"ok": False, "http_status": code, "error": err}


def _updates_mcp() -> dict[str, Any]:
    code, data = _get_mfd_internal("/api/apps/updates", timeout=20.0)
    if code == 200 and isinstance(data, dict):
        return {"ok": True, "updates": {
            "mcp_mode": data.get("mcp_mode"),
            "exposed_tool_count": data.get("exposed_tool_count"),
            "tier1": data.get("tier1") or [],
            "hygiene": data.get("hygiene") or {},
        }}
    err = data.get("error") if isinstance(data, dict) else "updates_unavailable"
    return {"ok": False, "http_status": code, "error": err}


def run_whitelisted_update(target: str) -> tuple[int, dict[str, Any]]:
    """Fixed argv only. The target selects a dict entry. It is never interpolated into a shell."""
    key = str(target or "").strip()
    if key == "cavalier-nod":
        return update_cavalier_nod()
    argv = SAFE_UPDATE_CMDS.get(key)
    if argv is None:
        return 400, {"ok": False, "error": "rejected", "message": "Target is not on the safe CLI whitelist."}
    cmd = list(argv)
    if key == "grok" and not os.path.isfile(cmd[0]) and os.path.isfile(_GROK_FALLBACK):
        cmd[0] = _GROK_FALLBACK
    if not os.path.isfile(cmd[0]):
        return 502, {"ok": False, "error": "binary_missing", "message": "That CLI is not installed for this user."}
    try:
        import subprocess
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=90,
            check=False,
        )
    except Exception as exc:
        return 502, {"ok": False, "error": "update_failed", "message": str(exc)[:180]}
    tail = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()[-800:]
    tail = tail.replace("\u2014", " - ").replace("\u2013", " - ")
    if proc.returncode == 0:
        return 200, {"ok": True, "target": key, "message": "Updated.", "output": tail}
    return 502, {"ok": False, "error": "update_failed", "target": key, "message": "The CLI update did not finish.", "output": tail}


def _post_mfd_operator(path: str, payload: dict[str, Any], timeout: float = 15.0) -> tuple[int, dict[str, Any]]:
    op_tok = _load_operator_token()
    br_tok = _load_token()
    if not op_tok or (br_tok and hmac.compare_digest(op_tok, br_tok)):
        return 403, {"ok": False, "error": "operator_token_not_split"}
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"{MFD_URL}{path}",
        data=data,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-Cavalier-Operator-Token": op_tok,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            err = json.loads(e.read().decode("utf-8"))
        except Exception:
            err = {"ok": False, "error": f"http_{e.code}"}
        return e.code, err
    except Exception as exc:
        return 503, {"ok": False, "error": f"mfd_unreachable:{type(exc).__name__}"}


def _fleet_ext_mcp(action: str, args: dict[str, Any], auth_scope: str, halt_check: Any) -> dict[str, Any]:
    if action == "power_status":
        return powerd_status()
    if action == "power_audit":
        return powerd_audit(limit=bounded_int(args.get("limit"), 30, 1, 100))
    if action == "cli_catalog":
        code, data = _get_mfd_internal("/api/cli-agents/catalog")
        return data if (code == 200 and isinstance(data, dict)) else {"ok": False, "http_status": code, "error": (data.get("error") if isinstance(data, dict) else "mfd_unreachable")}
    if action == "cli_runs":
        code, data = _get_mfd_internal("/api/cli-agents/runs")
        return data if (code == 200 and isinstance(data, dict)) else {"ok": False, "http_status": code, "error": (data.get("error") if isinstance(data, dict) else "mfd_unreachable")}
    if action == "cli_run_get":
        rid = str(args.get("run_id") or args.get("id") or "").strip()
        if not _SAFE_AUTO_ID_RE.match(rid):
            return {"ok": False, "error": "invalid_run_id"}
        code, data = _get_mfd_internal(f"/api/cli-agents/runs/{rid}")
        return data if (code == 200 and isinstance(data, dict)) else {"ok": False, "http_status": code, "error": (data.get("error") if isinstance(data, dict) else "mfd_unreachable")}

    # Operator-only fleet actions fail closed unless auth_scope == "operator"
    if action in ("power_wake", "power_lease", "power_unpin", "power_sleep", "cli_dispatch", "cli_cancel"):
        if auth_scope != "operator":
            return {"ok": False, "error": "operator_required", "message": f"{action} requires operator scope."}
        if action.startswith("power_"):
            return powerd_mutate(action[len("power_"):], args, halt_check)
        halted, halt_reason = halt_check()
        if halted:
            return {"ok": False, "error": "halt_active", "message": halt_reason}
        if action == "cli_dispatch":
            payload = {
                "agent_id": str(args.get("agent_id") or "").strip(),
                "workspace_slug": str(args.get("workspace_slug") or "").strip(),
                "prompt": str(args.get("prompt") or "").strip(),
                "profile": str(args.get("profile") or "read_only").strip(),
                "auto_wake": bool(args.get("auto_wake", False)),
                "case_id": str(args.get("case_id") or "").strip(),
                "timeout_secs": args.get("timeout_secs"),
            }
            code, data = _post_mfd_operator("/api/cli-agents/dispatch", payload, timeout=20.0)
            return data if (code in (200, 202) and isinstance(data, dict)) else {"ok": False, "http_status": code, "error": (data.get("error") if isinstance(data, dict) else "mfd_unreachable")}
        if action == "cli_cancel":
            rid = str(args.get("run_id") or args.get("id") or "").strip()
            if not _SAFE_AUTO_ID_RE.match(rid):
                return {"ok": False, "error": "invalid_run_id"}
            code, data = _post_mfd_operator(f"/api/cli-agents/runs/{rid}/cancel", {}, timeout=15.0)
            return data if (code == 200 and isinstance(data, dict)) else {"ok": False, "http_status": code, "error": (data.get("error") if isinstance(data, dict) else "mfd_unreachable")}
    return {"ok": False, "error": "unknown_action"}


DIFFUSER_URL = os.environ.get("CAVALIER_DIFFUSER_URL", "http://127.0.0.1:5820")
DIFFUSER_WORKER_CFG = Path(os.environ.get("CAVALIER_DIFFUSER_WORKER_CFG", "")) if os.environ.get("CAVALIER_DIFFUSER_WORKER_CFG", "").strip() else None
DIFFUSER_TOKEN_FILE = Path(os.environ.get("CAVALIER_DIFFUSER_TOKEN_FILE", "data/config/diffuser.token"))
ALLOWED_LOCAL_CAPS = {
    "gpu.service.control/v1",
    "gen.image.sdxl/v1",
    "audio.tts.kokoro/v1",
    "voice.tts.qwen/v1",
    "tool.a15.gpu-probe/v1",
    "tool.cpu.sha256/v1",
}


def _diffuser_bearer() -> str:
    try:
        if DIFFUSER_TOKEN_FILE.is_file():
            return DIFFUSER_TOKEN_FILE.read_text(encoding="utf-8").strip()
        if DIFFUSER_WORKER_CFG is not None and DIFFUSER_WORKER_CFG.is_file():
            return str(json.loads(DIFFUSER_WORKER_CFG.read_text(encoding="utf-8")).get("enroll_bearer") or "")
    except Exception:
        pass
    return ""


def _diffuser_api(method: str, path: str, body: dict[str, Any] | None = None, timeout: float = 15.0) -> dict[str, Any]:
    tok = _diffuser_bearer()
    headers = {"Accept": "application/json"}
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(f"{DIFFUSER_URL}{path}", data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return {"ok": False, "status": e.code, "error": e.read().decode("utf-8", errors="replace")[:300]}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _homelab_fleet_status() -> dict[str, Any]:
    raw = _diffuser_api("GET", "/v1/fleet/workers", timeout=8.0)
    ws = raw if isinstance(raw, list) else (raw.get("workers") if isinstance(raw, dict) else [])
    if not isinstance(ws, list):
        return {"ok": False, "error": "diffuser_unreachable", "detail": raw}
    out = []
    for w in ws:
        if not isinstance(w, dict):
            continue
        caps = [c.get("capability") if isinstance(c, dict) else str(c) for c in (w.get("capabilities") or [])]
        out.append({
            "worker_id": w.get("worker_id"),
            "status": w.get("status"),
            "accepting": w.get("accepting"),
            "vram_free_mib": w.get("live_vram_free") or w.get("vram_free_mib"),
            "gpu_util_pct": w.get("gpu_util_pct"),
            "capabilities": caps,
        })
    return {"ok": True, "diffuser_url": DIFFUSER_URL, "worker_count": len(out), "workers": out}


def _homelab_n8n_status() -> dict[str, Any]:
    import subprocess
    health_ok = False
    try:
        with urllib.request.urlopen("http://127.0.0.1:5678/healthz", timeout=4) as r:
            health_ok = r.status == 200
    except Exception:
        health_ok = False
    workflows: list[dict[str, Any]] = []
    try:
        out = subprocess.check_output(
            ["psql", "-U", "n8n", "-h", "127.0.0.1", "-d", "n8n", "-t", "-A", "-F", "|",
             "-c", 'SELECT id, name, active FROM workflow_entity ORDER BY "updatedAt" DESC LIMIT 20;'],
            text=True,
            timeout=5,
            stderr=subprocess.DEVNULL,
        )
        for ln in out.splitlines():
            parts = ln.split("|")
            if len(parts) >= 3:
                workflows.append({"id": parts[0], "name": parts[1], "active": parts[2] == "t"})
    except Exception:
        pass
    return {
        "ok": health_ok,
        "public_url": "https://n8n.thaladex.app",
        "loopback_url": "http://127.0.0.1:5678",
        "status": "online" if health_ok else "offline",
        "workflow_count": len(workflows),
        "workflows": workflows,
    }


def _homelab_services_health() -> dict[str, Any]:
    import subprocess
    svcs = [
        "uai-" + "diffuser",
        "diffuser-openai-gateway",
        "cavalier-nod",
        "cavalier-mfd",
        "cavalier-x-bridge",
        "cavalier-laya-140t",
        "cavalier-thaladex-mcp-bridge",
        "n8n",
        "beacon",
        "streamline",
    ]
    res = {}
    for s in svcs:
        try:
            st = subprocess.check_output(["systemctl", "is-active", f"{s}.service"], text=True, timeout=3).strip()
        except Exception as exc:
            st = getattr(exc, "output", "inactive").strip() if hasattr(exc, "output") else "inactive"
        res[s] = st
    return {"ok": True, "services": res}


def _load_token() -> str:
    if TOKEN_FILE.is_file():
        return TOKEN_FILE.read_text(encoding="utf-8").strip()
    return ""


def _load_operator_token() -> str:
    if OPERATOR_TOKEN_FILE.is_file():
        return OPERATOR_TOKEN_FILE.read_text(encoding="utf-8").strip()
    return ""


def _get_mfd_internal(path: str, timeout: float = 10.0) -> tuple[int, Any]:
    tok = _load_token()
    req = urllib.request.Request(
        f"{MFD_URL}{path}",
        method="GET",
        headers={"X-Cavalier-Bridge-Token": tok},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            err = json.loads(exc.read().decode("utf-8"))
        except Exception:
            err = {"error": f"http_{exc.code}"}
        return exc.code, err
    except Exception as exc:
        return 503, {"error": "mfd_unreachable", "detail": str(exc)}


def _post_mfd_internal(path: str, payload: dict[str, Any], timeout: float = 15.0) -> tuple[int, Any]:
    tok = _load_token()
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"{MFD_URL}{path}",
        data=data,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-Cavalier-Bridge-Token": tok,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            err = json.loads(exc.read().decode("utf-8"))
        except Exception:
            err = {"error": f"http_{exc.code}"}
        return exc.code, err
    except Exception as exc:
        return 503, {"error": "mfd_unreachable", "detail": str(exc)}


_HUNT_CATEGORIES = {"challenge", "giveaway", "grant", "watch"}
_HUNT_TRACKS = {"personal", "public_persona"}
_HUNT_TEXT = {
    "prize": 240,
    "deadline_nst": 160,
    "eligibility": 400,
    "blocker": 500,
    "next_step": 500,
    "niche_fit": 400,
    "source_query": 300,
}


_SAFE_MEDIA_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_ALLOWED_STAGE_MEDIA_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".mp4", ".mov", ".webm"})
_API_MEDIA_PREFIX = "/api/social/media/"


def _sanitize_media_ref(raw: Any) -> tuple[bool, str]:
    """Validate media_path/cover_path strictly as a safe basename-only string."""
    val = str(raw or "").strip()
    if not val:
        return True, ""
    if "\x00" in val or "\\" in val or ".." in val:
        return False, "invalid_media_path"
    candidate = val
    if val.startswith(_API_MEDIA_PREFIX):
        candidate = val[len(_API_MEDIA_PREFIX):]
    elif "/" in val:
        mdir_raw = os.environ.get("CAVALIER_MEDIA_DIR", "").strip()
        if not mdir_raw:
            return False, "invalid_media_path"
        try:
            p = Path(val)
            if p.parent.resolve() != Path(mdir_raw).expanduser().resolve():
                return False, "invalid_media_path"
            candidate = p.name
        except OSError:
            return False, "invalid_media_path"
    if not candidate or "/" in candidate or "\\" in candidate or ".." in candidate:
        return False, "invalid_media_path"
    if not _SAFE_MEDIA_NAME_RE.match(candidate):
        return False, "invalid_media_filename"
    if Path(candidate).suffix.lower() not in _ALLOWED_STAGE_MEDIA_EXTS:
        return False, "unsupported_media_extension"
    return True, candidate


def _hunt_https(value: Any) -> str | None:
    text = str(value or "").strip().replace("\u2014", "-").replace("\u2013", "-")
    if not text:
        return ""
    if not text.startswith("https://") or any(ch.isspace() for ch in text):
        return None
    if is_private_or_loopback_url(text):
        return None
    return text[:500]


def hunts_list_opportunities() -> dict[str, Any]:
    """Read tracked prospects from Cavalier MFD over the loopback bridge token."""
    code, data = _get_mfd_internal("/api/social/hunts")
    if code != 200 or not isinstance(data, dict):
        err = data.get("error") if isinstance(data, dict) else "mfd_unreachable"
        return {"ok": False, "http_status": code, "error": err, "opportunities": [], "counts": {}}
    keep = (
        "id", "slug", "title", "category", "rank", "status", "prize", "deadline_nst", "eligibility",
        "official_url", "rules_url", "rules_verified", "identity_track", "blocker", "next_step", "niche_fit",
    )
    opps = [{key: row.get(key) for key in keep} for row in (data.get("opportunities") or []) if isinstance(row, dict)]
    schedule = data.get("schedule") if isinstance(data.get("schedule"), dict) else {}
    return {
        "ok": True,
        "counts": data.get("counts") or {},
        "opportunities": opps,
        "schedule": {"connected": bool(schedule.get("connected")), "schedule": schedule.get("schedule")},
    }


def hunts_upsert_opportunity(args: dict[str, Any]) -> dict[str, Any]:
    """Validate a prospect and file it. Bridge status stays new or watching."""
    if not isinstance(args, dict):
        return {"ok": False, "error": "invalid_hunt", "message": "Opportunity must be an object."}
    title = str(args.get("title") or "").replace("\u2014", "-").replace("\u2013", "-").strip()
    if not title or len(title) > 180:
        return {"ok": False, "error": "invalid_hunt", "message": "Title is required."}
    payload: dict[str, Any] = {"title": title, "status": "new"}
    if str(args.get("category") or "").strip():
        category = str(args.get("category") or "").strip().lower()
        if category not in _HUNT_CATEGORIES:
            return {"ok": False, "error": "invalid_hunt", "message": "Category must be challenge, giveaway, grant, or watch."}
        payload["category"] = category
    if str(args.get("identity_track") or "").strip():
        track = str(args.get("identity_track") or "").strip().lower()
        if track not in _HUNT_TRACKS:
            return {"ok": False, "error": "invalid_hunt", "message": "Identity track must be personal or public_persona."}
        payload["identity_track"] = track
    if str(args.get("status") or "").strip():
        status = str(args.get("status") or "").strip().lower()
        if status not in ("new", "watching"):
            return {"ok": False, "error": "bridge_status_blocked", "message": "The bridge can only file a prospect as new or watching."}
        payload["status"] = status
    for key, limit in _HUNT_TEXT.items():
        if key in args:
            payload[key] = str(args.get(key) or "").replace("\u2014", "-").replace("\u2013", "-").strip()[:limit]
    for key in ("official_url", "rules_url"):
        if key in args:
            url = _hunt_https(args.get(key))
            if url is None:
                return {"ok": False, "error": "invalid_hunt", "message": "URLs must start with https:// or be empty."}
            payload[key] = url
    if "rules_verified" in args:
        raw = args.get("rules_verified")
        if isinstance(raw, bool):
            payload["rules_verified"] = raw
        elif raw in (0, 1, "0", "1"):
            payload["rules_verified"] = bool(int(raw))
        else:
            return {"ok": False, "error": "invalid_hunt", "message": "rules_verified must be true or false."}
    if str(args.get("slug") or "").strip():
        slug = str(args.get("slug") or "").strip().lower()
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug):
            return {"ok": False, "error": "invalid_hunt", "message": "Slug must be lowercase words separated by hyphens."}
        payload["slug"] = slug[:80]
    code, data = _post_mfd_internal("/api/social/hunts", payload)
    if not isinstance(data, dict):
        data = {"error": "mfd_error"}
    out = {"ok": code == 200 and bool(data.get("ok")), "http_status": code}
    out.update(data)
    return out


def _hud_direct(payload: dict[str, Any]) -> dict[str, Any]:
    """v41: POST a presentational HUD directive to Cavalier MFD over loopback (bridge token auth)."""
    code, res = _post_mfd_internal("/api/hud/direct", payload, timeout=6.0)
    ok = code == 200 and isinstance(res, dict) and bool(res.get("ok"))
    out: dict[str, Any] = {"ok": ok, "http_status": code}
    if ok:
        d = res.get("directive") or {}
        out.update({"seq": res.get("seq"), "action": d.get("action"), "directive_id": d.get("id"),
                    "shown": "Live on the owner's Cavalier MFD glass HUD (presentational only)."})
    else:
        out["error"] = (res or {}).get("error") if isinstance(res, dict) else "mfd_error"
        if isinstance(res, dict) and res.get("message"):
            out["message"] = res.get("message")
    return out


_SPAM_NOISE_RE = re.compile(
    r"(?:\bairdrop\b|\bpresale\b|\bwhitelist\b|\b100x\s+gem\b|\bdm\s+for\s+promo\b|\bfree\s+giveaway\b|\bclaim\s+now\b|\bmemecoin\b|\bpump\.fun\b)",
    re.IGNORECASE,
)


def _filter_x_items(items: list[dict[str, Any]], drop_self: bool = True) -> list[dict[str, Any]]:
    """Deduplicate canonical status URLs, drop spam noise, and skip operator self-posts during cold scouting."""
    own_h = persona_handle(load_persona()).lower()
    self_handles = {own_h, own_h.lstrip("@"), "@operator", "operator"}
    seen_urls: set[str] = set()
    clean: list[dict[str, Any]] = []
    for it in items or []:
        if not isinstance(it, dict):
            continue
        handle = str(it.get("author_handle") or "").strip().lower()
        text = str(it.get("source_text") or it.get("text") or "").strip()
        url = str(it.get("source_url") or it.get("url") or "").split("?")[0].strip()
        if drop_self and handle in self_handles:
            continue
        if not text or len(text) < 18:
            continue
        if _SPAM_NOISE_RE.search(text):
            continue
        key = url or text[:90].lower()
        if key in seen_urls:
            continue
        seen_urls.add(key)
        clean.append(it)
    return clean


class BridgeApp:
    def __init__(self) -> None:
        self.token = _load_token()
        self.operator_token = _load_operator_token()
        self.driver = HumanChromeDriver()
        self.governor = BurstGovernor()

    def auth_scope(self, header_val: str) -> str:
        raw = (header_val or "").strip()
        if raw.lower().startswith("bearer "):
            raw = raw[7:].strip()
        if not raw:
            return ""
        if self.operator_token and hmac.compare_digest(raw, self.operator_token):
            return "operator"
        if self.token and hmac.compare_digest(raw, self.token):
            return "agent"
        return ""

    def auth_ok(self, header_val: str) -> bool:
        return bool(self.auth_scope(header_val))

    def full_status(self) -> dict[str, Any]:
        return {
            "service": "cavalier-x-bridge",
            "driver": self.driver.status_dict(),
            "shaker": self.governor.snapshot(),
            "sample_next_delta_secs": next_post_delta_secs(),
        }

    def _is_mfd_halted(self) -> tuple[bool, str]:
        return read_mfd_halt_state()

    def _audit_window_override(self, source: str, enabled: bool, minutes: int, reason: str) -> bool:
        from datetime import datetime, timezone
        clean_reason = sanitize_text(str(reason or "").strip()) or "Explicit owner request"
        entry = {
            "ts_utc": datetime.now(timezone.utc).isoformat(),
            "source": source,
            "enabled": bool(enabled),
            "minutes": int(minutes),
            "reason": clean_reason[:240],
        }
        sys.stderr.write(
            f"[cavalier-x] AUDIT window_override source={source} enabled={enabled} minutes={minutes} reason={clean_reason[:120]}\n"
        )
        try:
            audit_path = Path(os.environ.get("CAVALIER_OVERRIDE_AUDIT_LOG", "data/window-override-audit.jsonl"))
            fd = os.open(str(audit_path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            try:
                os.fchmod(fd, 0o600)
            except OSError:
                pass
            with os.fdopen(fd, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry) + "\n")
                fh.flush()
            return True
        except OSError:
            return False

    def run_fetch(
        self,
        mode: str,
        tweet_url: str = "",
        limit: int = 12,
        bypass_cooldown: bool = False,
        override_window: bool = False,
    ) -> tuple[int, dict[str, Any]]:
        halted, halt_reason = self._is_mfd_halted()
        if halted:
            return HTTPStatus.LOCKED, {"ok": False, "error": "halted", "reason": halt_reason, "items": []}
        ok, reason = self.governor.can_start_fetch(bypass_cooldown=bypass_cooldown, override_window=override_window)
        if not ok:
            return HTTPStatus.TOO_MANY_REQUESTS, {"ok": False, "error": "shaker_blocked", "reason": reason, "items": []}
        self.governor.mark_burst_start()
        try:
            if mode == "tweet_comments":
                res = self.driver.fetch_tweet_comments(tweet_url, limit=limit)
            else:
                res = self.driver.fetch_mentions(limit=limit)
            if isinstance(res, dict) and isinstance(res.get("items"), list):
                res["items"] = _filter_x_items(res["items"], drop_self=True)
        except ValueError as exc:
            return HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_input", "reason": str(exc), "items": []}
        except Exception as exc:
            return HTTPStatus.BAD_GATEWAY, {"ok": False, "error": "fetch_failed", "reason": str(exc), "items": []}
        finally:
            self.governor.mark_burst_end("fetch")
        return (HTTPStatus.OK if res.get("ok") else HTTPStatus.CONFLICT), res

    def run_search(
        self,
        query: str,
        mode: str = "top",
        limit: int = 12,
        niche_tag: str = "",
        bypass_cooldown: bool = False,
        override_window: bool = False,
    ) -> tuple[int, dict[str, Any]]:
        halted, halt_reason = self._is_mfd_halted()
        if halted:
            return HTTPStatus.LOCKED, {"ok": False, "error": "halted", "reason": halt_reason, "items": []}
        ok, reason = self.governor.can_start_fetch(bypass_cooldown=bypass_cooldown, override_window=override_window)
        if not ok:
            return HTTPStatus.TOO_MANY_REQUESTS, {"ok": False, "error": "shaker_blocked", "reason": reason, "items": []}
        self.governor.mark_burst_start()
        try:
            res = self.driver.search_niche_posts(query=query, mode=mode, limit=limit, niche_tag=niche_tag)
            if isinstance(res, dict) and isinstance(res.get("items"), list):
                res["items"] = _filter_x_items(res["items"], drop_self=True)
        except ValueError as exc:
            return HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_input", "reason": str(exc), "items": []}
        except Exception as exc:
            return HTTPStatus.BAD_GATEWAY, {"ok": False, "error": "search_failed", "reason": str(exc), "items": []}
        finally:
            self.governor.mark_burst_end("fetch")
        return (HTTPStatus.OK if res.get("ok") else HTTPStatus.CONFLICT), res

    def run_publish(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        halted, halt_reason = self._is_mfd_halted()
        if halted:
            return HTTPStatus.LOCKED, {"ok": False, "error": "halted", "reason": halt_reason}
        dry_run = bool(payload.get("dry_run", False))
        override_window = bool(payload.get("override_window", False))
        if not dry_run:
            ok, reason = self.governor.can_start_publish(override_window=override_window)
            if not ok:
                return HTTPStatus.TOO_MANY_REQUESTS, {"ok": False, "error": "shaker_blocked", "reason": reason}
        self.governor.mark_burst_start()
        try:
            res = self.driver.publish_single_post(
                text=str(payload.get("text") or ""),
                reply_to_url=payload.get("reply_to_url") or None,
                media_path=payload.get("media_path") or None,
                dry_run=dry_run,
            )
        except ValueError as exc:
            return HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_input", "reason": str(exc)}
        except Exception as exc:
            return HTTPStatus.BAD_GATEWAY, {"ok": False, "error": "publish_failed", "reason": str(exc)}
        finally:
            self.governor.mark_burst_end("publish" if not dry_run else "dry_run")
        return (HTTPStatus.OK if res.get("ok") else HTTPStatus.CONFLICT), res


    def run_publish_thread(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        halted, halt_reason = self._is_mfd_halted()
        if halted:
            return HTTPStatus.LOCKED, {"ok": False, "error": "halted", "reason": halt_reason}
        dry_run = bool(payload.get("dry_run", False))
        override_window = bool(payload.get("override_window", False))
        if not dry_run:
            ok, reason = self.governor.can_start_publish(override_window=override_window)
            if not ok:
                return HTTPStatus.TOO_MANY_REQUESTS, {"ok": False, "error": "shaker_blocked", "reason": reason}
        posts = payload.get("posts")
        if not isinstance(posts, list) or not posts:
            return HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_input", "reason": "posts list required."}
        self.governor.mark_burst_start()
        try:
            res = self.driver.publish_thread(posts=posts, dry_run=dry_run)
        except ValueError as exc:
            return HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_input", "reason": str(exc)}
        except Exception as exc:
            return HTTPStatus.BAD_GATEWAY, {"ok": False, "error": "publish_thread_failed", "reason": str(exc)}
        finally:
            self.governor.mark_burst_end("publish" if not dry_run else "dry_run")
        return (HTTPStatus.OK if res.get("ok") else HTTPStatus.CONFLICT), res

    def handle_mcp(self, rpc: dict[str, Any], auth_scope: str = "agent") -> dict[str, Any]:
        req_id = rpc.get("id")
        method = rpc.get("method", "")
        params = rpc.get("params") or {}

        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "cavalier-x-bridge", "version": "1.2.0"},
                    "instructions": (
                        "Cavalier Social + Homelab + GitHub & Charts Bridge (Read-Only X + Studio Staging + Live Diffuser Fleet & n8n + Operator GitHub + Benchmark Charts). Use github_list_repos, github_repo_overview, github_list_issues, github_get_issue, github_audit_repo_checklist, github_triage_to_comms, and github_generate_chart for GitHub repos, issue triage, repo design audits, and 16:9 benchmark charts. Use hf_account_overview, hf_local_inventory and hf_audit_model_card for read-only Hugging Face Hub status, local distilled exports and model-card hygiene audits (read skills `github-management`, `github-repo-design`, `benchmark-chart-style`, and `Operator-brand-theme` first). NEVER post to GitHub directly; stage issue/PR replies into 1 Comms via github_triage_to_comms for owner approval.  Use hud_present, hud_focus_node, hud_show_card, hud_show_media and hud_clear to choose what the owner sees on the Cavalier MFD glass HUD (human eyes: short titles, real numbers only, presentational only, never approval).  Use homelab_fleet_status (Echo RTX 3060, Warp RTX 2070, A15 RTX 4060, NUC, Colab, Columbus), homelab_diffuser_jobs, homelab_n8n_status, and homelab_services_health when asked about the homelab, GPUs, Diffuser, or n8n. "
                        "ALWAYS read skills `social-voice-and-claims-gate`, `x-thread-and-reply-chain`, and `x-discovery-and-reply-playbook` before drafting any X post, thread, or reply. "
                        "Check `x_status` first; if CIRCUIT_OPEN or NEEDS_LOGIN, stop immediately and alert the owner. "
                        "Never publish directly; stage all threads in Studio (`social_create_post`, `social_update_post`, `social_reorder_thread`, `social_generate_slide`) "
                        "and all candidate replies via `x_stage_social_draft`, run `social_check_already_posted` before staging originals, "
                        "and obey hard brand rules: Operator persona only, first-person I/my, zero em/en dashes, zero Built-with-AI tags, zero AI-polish buzzwords, max 1 single 16:9 image per post, Diffuser naming. "
                        "Use hunts_list_opportunities and hunts_upsert_opportunity for the daily morning hardware hunt. File prospects as new or watching only. Never submit a form, never enter a giveaway, and never mark a prospect entered or won."
                    ),
                },
            }
        if method in ("notifications/initialized", "ping"):
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": listed_mcp_tools(), "mcp_mode": mcp_mode()}}
        if method == "tools/call":
            tname = str(params.get("name") or "")
            args = params.get("arguments") or {}
            if not isinstance(args, dict):
                args = {}
            resolved = resolve_mcp_call(tname, args)
            if resolved is None:
                out = {"ok": False, "error": "unknown_action", "message": "Action is not part of this tool."}
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"content": [{"type": "text", "text": json.dumps(out, indent=2)}]},
                }
            tname, args = resolved
            if tname == "__mfd_updates__":
                out = _updates_mcp()
            elif tname in ("__focus_summary__", "__focus_add__", "__focus_complete__"):
                action = {"__focus_summary__": "summary", "__focus_add__": "add_goal", "__focus_complete__": "complete_goal"}[tname]
                out = _focus_mcp(action, args)
            elif tname == "x_status":
                out = self.full_status()
            elif tname == "x_fetch_mentions":
                limit = max(1, min(25, int(args.get("limit") or 18)))
                ov = bool(args.get("override_window", False)) if auth_scope == "operator" else False
                _, out = self.run_fetch("mentions", limit=limit, bypass_cooldown=False, override_window=ov)
                if out.get("ok") and out.get("items"):
                    _, ing = _post_mfd_internal("/api/social/ingest", {"items": out["items"]})
                    out["mfd_ingest"] = ing
            elif tname == "x_fetch_tweet_comments":
                url = str(args.get("tweet_url") or "")
                limit = max(1, min(15, int(args.get("limit") or 12)))
                ov = bool(args.get("override_window", False)) if auth_scope == "operator" else False
                _, out = self.run_fetch("tweet_comments", tweet_url=url, limit=limit, bypass_cooldown=False, override_window=ov)
                if out.get("ok") and out.get("items"):
                    _, ing = _post_mfd_internal("/api/social/ingest", {"items": out["items"]})
                    out["mfd_ingest"] = ing
            elif tname == "x_search_niche":
                q = str(args.get("query") or "").strip()
                ntag = str(args.get("niche_tag") or "").strip()
                mode = str(args.get("mode") or "top").strip()
                limit = max(1, min(25, int(args.get("limit") or 18)))
                ov = bool(args.get("override_window", False)) if auth_scope == "operator" else False
                _, out = self.run_search(q, mode=mode, limit=limit, niche_tag=ntag, bypass_cooldown=False, override_window=ov)
                if out.get("ok") and out.get("items"):
                    _, ing = _post_mfd_internal("/api/social/ingest", {"items": out["items"]})
                    out["mfd_ingest"] = ing
            elif tname == "x_window_override":
                # Policy (v49): MCP x_window_override is an intentionally accepted, bounded agent
                # capability (5..120m TTL, fail-closed MFD HALT check, 0600 JSONL audit) so Operator
                # can ask Cavalier in chat to override X after-hours. Silent per-call bypasses
                # (override_window / manual_override) remain strictly operator-only.
                halted, halt_reason = self._is_mfd_halted()
                if halted:
                    out = {"ok": False, "error": "halted", "reason": halt_reason}
                else:
                    enabled = bool(args.get("enabled", False))
                    reason_txt = sanitize_text(str(args.get("reason") or "").strip()) or "Requested via Nod conversational MCP"
                    if enabled:
                        raw_mins = args.get("minutes")
                        if raw_mins is None:
                            raw_mins = args.get("duration_minutes")
                        if raw_mins is None:
                            raw_mins = args.get("ttl_minutes")
                        mins = bounded_int(raw_mins, 60, 5, 120)
                    else:
                        mins = 0
                    if not self._audit_window_override("mcp_agent", enabled, mins, reason_txt):
                        out = {"ok": False, "error": "audit_write_failed", "message": "Unable to persist window-override audit log."}
                    else:
                        res = self.governor.set_window_override(minutes=mins) if enabled else self.governor.clear_window_override()
                        snap = self.governor.snapshot()
                        out = {"ok": True, **res, "reason": reason_txt, "nl": snap["nl"], "shaker": snap}
            elif tname == "x_stage_social_draft":
                text = str(
                    args.get("text")
                    or args.get("body")
                    or args.get("draft")
                    or args.get("reply")
                    or args.get("reply_text")
                    or ""
                ).strip()
                if not text:
                    out = {
                        "ok": False,
                        "error": "missing_text",
                        "message": "Draft text is required; pass non-empty 'text'.",
                    }
                else:
                    reply_url = str(args.get("reply_to_url") or "").strip()
                    if reply_url:
                        validate_x_status_url(reply_url)
                    default_h = persona_handle(load_persona())
                    author_handle = str(args.get("author_handle") or default_h).strip() or default_h
                    _, out = _post_mfd_internal(
                        "/api/social/ingest",
                        {
                            "items": [
                                {
                                    "platform": "x",
                                    "kind": "comment" if reply_url else "new_post",
                                    "author_handle": author_handle,
                                    "author_name": author_handle,
                                    "source_text": str(args.get("context_note") or "Staged by Cavalier"),
                                    "source_url": reply_url,
                                    "user_reply": text,
                                    "status": "SAVED",
                                }
                            ]
                        },
                    )
                    if isinstance(out, dict):
                        out["staged_text"] = text
                        out["author_handle"] = author_handle
            elif tname == "social_list_studio_threads":
                _, data = _get_mfd_internal("/api/social")
                items = [
                    it for it in (data.get("items") or [])
                    if it.get("kind") in ("studio", "new_post") and it.get("status") in ("INBOX", "DRAFTING", "PROOFED", "SAVED")
                ]
                _, med = _get_mfd_internal("/api/social/media")
                out = {
                    "ok": True,
                    "studio_posts": [
                        {
                            "id": it["id"],
                            "thread_tag": it.get("niche_tag", ""),
                            "title": it.get("source_text", ""),
                            "status": it.get("status", ""),
                            "media": Path(it["media_path"]).name if it.get("media_path") else "",
                            "text": it.get("final_text") or it.get("proofed_reply") or it.get("user_reply") or "",
                        }
                        for it in items
                    ],
                    "available_media": [f["name"] for f in (med.get("files") or [])],
                }
            elif tname == "social_list_scout":
                lim = max(1, min(30, int(args.get("limit") or 15)))
                _, data = _get_mfd_internal("/api/social")
                scouts = [
                    it for it in (data.get("items") or [])
                    if it.get("kind") == "scout" and it.get("status") in ("INBOX", "DRAFTING", "PROOFED")
                ]
                scouts.sort(key=lambda x: int(x.get("scout_score") or 0), reverse=True)
                out = {
                    "ok": True,
                    "scout_posts": [
                        {
                            "id": it["id"],
                            "score": it.get("scout_score", 0),
                            "author": it.get("author_handle", ""),
                            "url": it.get("source_url", ""),
                            "source_text": it.get("source_text", ""),
                            "angle": it.get("scout_angle", ""),
                            "current_draft": it.get("final_text") or it.get("proofed_reply") or it.get("user_reply") or "",
                        }
                        for it in scouts[:lim]
                    ],
                }
            elif tname == "social_create_post":
                mf = str(args.get("media_filename") or "").strip()
                mpath = str(Path(os.environ.get("CAVALIER_MEDIA_DIR", "data/media")) / Path(mf).name) if mf else ""
                _, out = _post_mfd_internal(
                    "/api/social/new",
                    {
                        "kind": "studio",
                        "niche_tag": str(args.get("thread_tag") or "New X Post"),
                        "source_text": str(args.get("title") or "Drafted with Cava"),
                        "user_reply": str(args.get("text") or ""),
                        "media_path": mpath,
                    },
                )
            elif tname == "x_stage_article":
                ok_cov, clean_cov = _sanitize_media_ref(args.get("cover_path") or args.get("media_path"))
                if not ok_cov:
                    out = {"ok": False, "error": clean_cov, "message": "Invalid cover_path."}
                else:
                    _, out = _post_mfd_internal(
                        "/api/social/new",
                        {
                            "kind": "studio",
                            "format_kind": "x_article",
                            "article_title": str(args.get("title") or args.get("article_title") or "").strip(),
                            "user_reply": str(args.get("body") or args.get("text") or "").strip(),
                            "cover_path": clean_cov,
                            "media_path": clean_cov,
                            "status": "SAVED",
                        },
                    )
            elif tname in ("metrics_history", "metrics_summary"):
                lim = bounded_int(args.get("limit"), 30, 1, 365)
                ml = MetricsLogger(
                    Path(os.environ.get("CAVALIER_DB_PATH", "data/cavalier.db")),
                    persona=load_persona(),
                )
                out = ml.summary(limit=lim)
            elif tname == "metrics_snapshot":
                surfaces = args.get("surfaces") if isinstance(args.get("surfaces"), list) else None
                ov_data = (
                    args.get("override_data")
                    if (auth_scope == "operator" and isinstance(args.get("override_data"), dict))
                    else None
                )
                ml = MetricsLogger(
                    Path(os.environ.get("CAVALIER_DB_PATH", "data/cavalier.db")),
                    persona=load_persona(),
                )
                out = ml.take_snapshot(surfaces=surfaces, override_data=ov_data)
            elif tname == "social_update_post":
                iid = str(args.get("item_id") or args.get("id") or "").strip()
                if not _SAFE_ITEM_ID_RE.match(iid):
                    out = {"ok": False, "error": "invalid_id", "message": "Invalid item_id."}
                else:
                    payload = {"user_reply": str(args.get("text") or "").strip()}
                    media_err = ""
                    if "title" in args:
                        payload["source_text"] = str(args["title"]).strip()
                    if "thread_tag" in args:
                        payload["niche_tag"] = str(args["thread_tag"]).strip()
                    if "format_kind" in args:
                        payload["format_kind"] = str(args["format_kind"]).strip()
                    if "article_title" in args:
                        payload["article_title"] = str(args["article_title"]).strip()
                    if "cover_path" in args:
                        ok_c, clean_c = _sanitize_media_ref(args.get("cover_path"))
                        if not ok_c:
                            media_err = clean_c
                        else:
                            payload["cover_path"] = clean_c
                    if not media_err and "media_filename" in args:
                        ok_m, clean_m = _sanitize_media_ref(args.get("media_filename"))
                        if not ok_m:
                            media_err = clean_m
                        else:
                            payload["media_path"] = clean_m
                    if not media_err and "media_path" in args:
                        ok_mp, clean_mp = _sanitize_media_ref(args.get("media_path"))
                        if not ok_mp:
                            media_err = clean_mp
                        else:
                            payload["media_path"] = clean_mp
                    if media_err:
                        out = {"ok": False, "error": media_err, "message": "Invalid media/cover reference."}
                    else:
                        _, out = _post_mfd_internal(f"/api/social/{iid}/save-reply", payload)
            elif tname == "social_reorder_thread":
                _, out = _post_mfd_internal(
                    "/api/social/thread/reorder",
                    {
                        "thread_key": str(args.get("thread_key") or "").strip(),
                        "ordered_ids": list(args.get("ordered_ids") or []),
                    },
                )
            elif tname == "social_generate_slide":
                iid = str(args.get("item_id") or "").strip()
                if not _SAFE_ITEM_ID_RE.match(iid):
                    out = {"ok": False, "error": "invalid_id", "message": "Invalid item_id."}
                else:
                    _, out = _post_mfd_internal(
                        f"/api/social/{iid}/generate-slide",
                        {"hint": str(args.get("hint") or "").strip()},
                        timeout=75.0,
                    )
            elif tname == "social_archive_items":
                ids = args.get("ids") if isinstance(args.get("ids"), list) else []
                _, out = _post_mfd_internal("/api/social/bulk-archive", {"ids": ids})
            elif tname == "homelab_fleet_status":
                out = _homelab_fleet_status()
            elif tname == "homelab_diffuser_jobs":
                lim = max(1, min(25, int(args.get("limit") or 10)))
                raw = _diffuser_api("GET", f"/v1/fleet/jobs?limit={lim}", timeout=8.0)
                out = raw if isinstance(raw, dict) else {"ok": True, "jobs": raw}
            elif tname == "homelab_diffuser_dispatch":
                halted, halt_reason = self._is_mfd_halted()
                if halted:
                    out = {"ok": False, "error": "halted", "http_status": 423, "reason": halt_reason}
                else:
                    cap = str(args.get("capability") or "").strip()
                    inp = args.get("input") if isinstance(args.get("input"), dict) else {}
                    wid = str(args.get("worker_id") or "").strip()
                    if cap not in ALLOWED_LOCAL_CAPS:
                        out = {"ok": False, "error": "capability_not_allowed", "allowed": sorted(ALLOWED_LOCAL_CAPS)}
                    else:
                        req_body: dict[str, Any] = {"capability": cap, "input": inp, "async": False}
                        if wid:
                            req_body["worker_id"] = wid
                        out = _diffuser_api("POST", "/v1/fleet/jobs", body=req_body, timeout=60.0)
            elif tname == "homelab_n8n_status":
                out = _homelab_n8n_status()
            elif tname == "homelab_services_health":
                out = _homelab_services_health()
            elif tname == "social_clear_scout":
                bkt = str(args.get("bucket") or "scout").strip().lower()
                _, out = _post_mfd_internal("/api/social/bulk-archive", {"bucket": bkt})
            elif tname == "social_check_already_posted":
                _, out = _post_mfd_internal("/api/social/check-duplicate", {"text": str(args.get("text") or "")})
            elif tname == "github_list_repos":
                out = github_list_repos(
                    visibility=str(args.get("visibility") or "all"),
                    limit=int(args.get("limit") or 25),
                )
            elif tname == "github_repo_overview":
                out = github_repo_overview(repo=str(args.get("repo") or ""))
            elif tname == "github_list_issues":
                out = github_list_issues(
                    repo=str(args.get("repo") or ""),
                    kind=str(args.get("kind") or "issue"),
                    state=str(args.get("state") or "open"),
                    limit=int(args.get("limit") or 15),
                )
            elif tname == "github_get_issue":
                out = github_get_issue(
                    repo=str(args.get("repo") or ""),
                    number=int(args.get("number") or 0),
                    kind=str(args.get("kind") or "issue"),
                )
            elif tname == "github_audit_repo_checklist":
                out = github_audit_repo_checklist(repo=str(args.get("repo") or ""))
            elif tname == "github_triage_to_comms":
                raw_repo = str(args.get("repo") or "").strip().split("/")[-1]
                num = int(args.get("number") or 0)
                k_seg = "pull" if str(args.get("kind") or "issue").strip().lower() in ("pr", "pull", "pulls") else "issues"
                gh_owner = _gh_owner()
                if not raw_repo or num <= 0:
                    out = {"ok": False, "error": "repo and positive number are required."}
                elif not gh_owner:
                    out = {"ok": False, "error": "github_owner_not_configured"}
                else:
                    gh_url = f"https://github.com/{gh_owner}/{raw_repo}/{k_seg}/{num}"
                    author = str(args.get("author_handle") or "github-user").strip().lstrip("@")
                    payload = {
                        "platform": "github",
                        "author_handle": f"@{author}",
                        "source_ref": gh_url,
                        "source_body": f"[{gh_owner}/{raw_repo} #{num}] " + str(args.get("source_summary") or "").strip(),
                        "draft_text": str(args.get("draft_text") or "").strip(),
                        "context_type": "github_reply",
                    }
                    code_c, resp_c = _post_mfd_internal("/api/comms/ingest", payload)
                    out = {
                        "ok": code_c in (200, 201),
                        "http_status": code_c,
                        "target_url": gh_url,
                        "staged_in": "1 Comms (requires owner Approve click to post)",
                        "response": resp_c,
                    }
            elif tname == "hf_account_overview":
                out = hf_account_overview(owner=str(args.get("owner") or ""), refresh=bool(args.get("refresh")))
            elif tname == "hf_local_inventory":
                out = hf_local_inventory(refresh=bool(args.get("refresh")))
            elif tname == "hf_audit_model_card":
                out = hf_audit_model_card(target=str(args.get("target") or ""))
            elif tname == "github_generate_chart":
                out = github_generate_chart(
                    spec=args.get("spec") or {},
                    prefix=str(args.get("prefix") or ""),
                )
            elif tname == "hud_present":
                out = _hud_direct({"action": "present", "surface": str(args.get("surface") or ""),
                                   "subtab": str(args.get("subtab") or ""), "wing_tab": str(args.get("wing_tab") or ""),
                                   "reason": str(args.get("reason") or "")})
            elif tname == "hud_focus_node":
                out = _hud_direct({"action": "focus_node", "node_id": str(args.get("node_id") or ""),
                                   "reason": str(args.get("reason") or "")})
            elif tname == "hud_show_card":
                out = _hud_direct({
                    "action": "show_card", "title": str(args.get("title") or ""), "kind": str(args.get("kind") or "brief"),
                    "summary": str(args.get("summary") or ""),
                    "metrics": args.get("metrics") if isinstance(args.get("metrics"), list) else [],
                    "items": args.get("items") if isinstance(args.get("items"), list) else [],
                    "action_hint": str(args.get("action_hint") or ""), "reason": str(args.get("reason") or ""),
                })
            elif tname == "hud_show_media":
                out = _hud_direct({"action": "show_media", "filename": str(args.get("filename") or ""),
                                   "caption": str(args.get("caption") or ""), "reason": str(args.get("reason") or "")})
            elif tname == "hud_clear":
                out = _hud_direct({"action": "clear", "reason": "Cavalier released the HUD"})
            elif tname == "handoff_list":
                out = handoff_list(subdir=str(args.get("subdir") or ""))
            elif tname == "handoff_read":
                out = handoff_read(
                    rel_path=str(args.get("rel_path") or ""),
                    max_chars=int(args.get("max_chars") or 32000),
                )
            elif tname == "handoff_import_media":
                if auth_scope != "operator":
                    out = {"ok": False, "error": "operator_required", "message": "handoff_import_media requires operator token."}
                else:
                    out = handoff_import_media(
                        rel_path=str(args.get("rel_path") or ""),
                        target_name=str(args.get("target_name") or ""),
                    )
            elif tname == "hunts_list_opportunities":
                out = hunts_list_opportunities()
            elif tname == "hunts_upsert_opportunity":
                out = hunts_upsert_opportunity(args if isinstance(args, dict) else {})
            elif tname == "arena_status":
                out = arena_status()
            elif tname == "arena_list_suites":
                out = arena_list_suites()
            elif tname == "arena_leaderboard":
                out = arena_leaderboard(suite_id=str(args.get("suite_id") or args.get("suite") or ""))
            elif tname == "arena_list_runs":
                out = arena_list_runs(
                    run_id=str(args.get("run_id") or ""),
                    limit=bounded_int(args.get("limit"), 20, 1, 50),
                )
            elif tname == "arena_trigger_run":
                out = arena_trigger_run(args if isinstance(args, dict) else {}, self._is_mfd_halted)
            elif tname == "projects_progress_report":
                out = projects_progress_report(
                    project_limit=bounded_int(args.get("project_limit"), 10, 1, 25),
                    report_limit=bounded_int(args.get("report_limit"), 10, 1, 25),
                )
            elif tname.startswith("__auto_") and tname.endswith("__"):
                out = _automations_mcp(tname[len("__auto_"):-2], args if isinstance(args, dict) else {})
            elif tname.startswith("__fleet_") and tname.endswith("__"):
                out = _fleet_ext_mcp(tname[len("__fleet_"):-2], args if isinstance(args, dict) else {}, auth_scope, self._is_mfd_halted)
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Unknown tool: {tname}"},
                }
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": json.dumps(out, indent=2)}]},
            }

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Unsupported method: {method}"},
        }


def bounded_int(raw: Any, default: int, lo: int, hi: int) -> int:
    """v47 audit: a junk limit from a caller clamps to the default instead of killing the socket."""
    try:
        val = int(raw) if raw not in (None, "") else default
    except (TypeError, ValueError, OverflowError):
        val = default
    return max(lo, min(hi, val))


def loopback_host(host: str) -> bool:
    return str(host or "").strip() in ("127.0.0.1", "localhost", "::1")


def make_handler(app: BridgeApp):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            sys.stderr.write(f"[cavalier-x] {self.address_string()} - {fmt % args}\n")

        def _send_json(self, status: int, data: Any) -> None:
            raw = json.dumps(data).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict[str, Any]:
            ok_f, length = _parse_content_length(self.headers)
            if not ok_f:
                self.close_connection = True
                raise ValueError("ambiguous framing")
            if length <= 0:
                return {}
            if length > 2_000_000:
                drain_request_body(self.rfile, self.headers)
                raise ValueError("payload too large")
            raw = self.rfile.read(length)
            if len(raw) != length:
                self.close_connection = True
                raise ValueError("incomplete body")
            parsed = json.loads(raw.decode("utf-8"))
            if not isinstance(parsed, dict):
                raise ValueError("JSON object expected")
            return parsed

        def _require_auth(self, require_operator: bool = False) -> bool:
            scope = app.auth_scope(self.headers.get("Authorization", ""))
            if not scope:
                if not drain_request_body(self.rfile, self.headers):
                    self.close_connection = True
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"})
                return False
            if require_operator and scope != "operator":
                if not drain_request_body(self.rfile, self.headers):
                    self.close_connection = True
                self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "operator_token_required"})
                return False
            return True

        def do_GET(self) -> None:
            path = self.path.split("?")[0]
            if path == "/health":
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "status": "ok",
                        "service": "cavalier-x-bridge",
                        "nl_awake": is_nl_awake()["awake"],
                        "session_state": app.driver.session_state,
                        "mcp_mode": mcp_mode(),
                        "exposed_tool_count": len(listed_mcp_tools()),
                        "token_split": bool(app.operator_token and app.operator_token != app.token),
                    },
                )
                return
            if path == "/api/x/status":
                if not self._require_auth():
                    return
                self._send_json(HTTPStatus.OK, app.full_status())
                return
            if path == "/api/x/window-override":
                if not self._require_auth():
                    return
                snap = app.governor.snapshot()
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "active": snap["window_override_active"],
                        "override_until_utc": snap["window_override_until_utc"],
                        "remaining_secs": snap["window_override_remaining_secs"],
                        "nl": snap["nl"],
                        "shaker": snap,
                    },
                )
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})

        def do_POST(self) -> None:
            path = self.path.split("?")[0]
            if not self._require_auth(require_operator=(path in PRIVILEGED_PATHS)):
                return
            try:
                body = self._read_json()
            except Exception:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid_json"})
                return

            scope = app.auth_scope(self.headers.get("Authorization", ""))
            is_operator = (scope == "operator")
            if path == "/mcp":
                resp = app.handle_mcp(body, auth_scope=scope)
                self._send_json(HTTPStatus.OK, resp)
                return
            if path == "/api/x/session/check":
                res = app.driver.check_session()
                self._send_json(HTTPStatus.OK if res.get("ok") else HTTPStatus.CONFLICT, res)
                return
            if path == "/api/x/window-override":
                halted, halt_reason = app._is_mfd_halted()
                if halted:
                    self._send_json(HTTPStatus.LOCKED, {"ok": False, "error": "halted", "reason": halt_reason})
                    return
                enabled = bool(body.get("enabled", False))
                reason_txt = sanitize_text(str(body.get("reason") or "").strip()) or "Operator HTTP toggle"
                mins = bounded_int(body.get("minutes"), 120, 5, 720) if enabled else 0
                if not app._audit_window_override("http_operator", enabled, mins, reason_txt):
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": "audit_write_failed"})
                    return
                ov_res = app.governor.set_window_override(minutes=mins) if enabled else app.governor.clear_window_override()
                snap = app.governor.snapshot()
                self._send_json(HTTPStatus.OK, {"ok": True, **ov_res, "nl": snap["nl"], "shaker": snap})
                return
            if path == "/api/x/fetch":
                mode = str(body.get("mode") or "mentions")
                url = str(body.get("url") or body.get("tweet_url") or "")
                limit = bounded_int(body.get("limit"), 12, 1, 15)
                bypass = bool(body.get("manual_override", False)) if is_operator else False
                ov = bool(body.get("override_window", False)) if is_operator else False
                code, res = app.run_fetch(mode, tweet_url=url, limit=limit, bypass_cooldown=bypass, override_window=ov)
                self._send_json(code, res)
                return
            if path == "/api/x/search":
                q = str(body.get("query") or "").strip()
                mode = str(body.get("mode") or "top").strip()
                ntag = str(body.get("niche_tag") or "").strip()
                limit = bounded_int(body.get("limit"), 18, 1, 25)
                bypass = bool(body.get("manual_override", False)) if is_operator else False
                ov = bool(body.get("override_window", False)) if is_operator else False
                code, res = app.run_search(q, mode=mode, limit=limit, niche_tag=ntag, bypass_cooldown=bypass, override_window=ov)
                self._send_json(code, res)
                return
            if path == "/api/x/profile-posts":
                halted, halt_reason = app._is_mfd_halted()
                if halted:
                    self._send_json(HTTPStatus.LOCKED, {"ok": False, "error": "halted", "reason": halt_reason, "items": []})
                    return
                handle = str(body.get("handle") or persona_handle(load_persona())).lstrip("@")
                limit = bounded_int(body.get("limit"), 20, 1, 30)
                ov = bool(body.get("override_window", False)) if is_operator else False
                bypass = bool(body.get("manual_override", True)) if is_operator else False
                ok_g, reason_g = app.governor.can_start_fetch(
                    bypass_cooldown=bypass,
                    override_window=ov,
                )
                if not ok_g:
                    self._send_json(HTTPStatus.TOO_MANY_REQUESTS, {"ok": False, "error": "shaker_blocked", "reason": reason_g, "items": []})
                    return
                app.governor.mark_burst_start()
                try:
                    res = app.driver.fetch_own_profile_posts(handle=handle, limit=limit)
                finally:
                    app.governor.mark_burst_end("fetch")
                self._send_json(HTTPStatus.OK if res.get("ok") else HTTPStatus.CONFLICT, res)
                return
            if path in ("/api/x/publish-thread", "/api/x/publish-reply-chain"):
                halted, halt_reason = app._is_mfd_halted()
                if halted:
                    self._send_json(HTTPStatus.LOCKED, {"ok": False, "error": "halted", "reason": halt_reason})
                    return
                code, res = app.run_publish_thread(body)
                self._send_json(code, res)
                return
            if path in ("/api/x/publish", "/api/x/publish-reply"):
                halted, halt_reason = app._is_mfd_halted()
                if halted:
                    self._send_json(HTTPStatus.LOCKED, {"ok": False, "error": "halted", "reason": halt_reason})
                    return
                dry_run = bool(body.get("dry_run", False))
                if not dry_run:
                    ok_g, why_g = app.governor.can_start_publish(override_window=bool(body.get("override_window", False)))
                    if not ok_g:
                        self._send_json(HTTPStatus.TOO_MANY_REQUESTS, {"ok": False, "error": "shaker_hold", "reason": why_g})
                        return
                code, res = app.run_publish(body)
                self._send_json(code, res)
                return
            if path == "/api/x/circuit/reset":
                app.driver.reset_circuit()
                self._send_json(HTTPStatus.OK, {"ok": True, "status": app.full_status()})
                return
            if path == "/api/updates/run":
                halted, halt_reason = app._is_mfd_halted()
                if halted:
                    self._send_json(HTTPStatus.LOCKED, {"ok": False, "error": "halted", "reason": halt_reason})
                    return
                code_u, res_u = run_whitelisted_update(str(body.get("target") or ""))
                self._send_json(code_u, res_u)
                return
            if path == "/api/github/investigate":
                res_inv = github_investigate_target(
                    repo=str(body.get("repo") or ""),
                    number=body.get("number"),
                    kind=str(body.get("kind") or "issue"),
                    query=str(body.get("query") or ""),
                )
                self._send_json(HTTPStatus.OK if res_inv.get("ok") else HTTPStatus.BAD_REQUEST, res_inv)
                return
            if path == "/api/github/comment":
                code_gh, res_gh = github_post_approved_comment(
                    url=str(body.get("url") or ""),
                    body=str(body.get("body") or ""),
                )
                self._send_json(code_gh, res_gh)
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})

    return Handler


def main() -> None:
    if not loopback_host(HOST):
        # v47 audit: the bridge holds the X session, GitHub CLI and update runner. A stray
        # CAVALIER_X_HOST=0.0.0.0 must never expose it beyond loopback.
        sys.stderr.write("[cavalier-x] refusing non-loopback bind; set CAVALIER_X_HOST=127.0.0.1\n")
        raise SystemExit(2)
    app = BridgeApp()
    # Start Xvfb + Chrome parked quietly on about:blank so login-helper can attach anytime
    app.driver.ensure_browser()
    srv = ThreadingHTTPServer((HOST, PORT), make_handler(app))

    def _shutdown(_signum: int, _frame: Any) -> None:
        app.driver.stop()
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)
    sys.stderr.write(f"[cavalier-x] listening on http://{HOST}:{PORT}\n")
    try:
        srv.serve_forever()
    finally:
        app.driver.stop()


if __name__ == "__main__":
    main()
