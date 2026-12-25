<p align="center"><img src="docs/assets/cavalier-mark.png" alt="Cavalier mark" width="88"></p>

# Cavalier

### One cockpit. Every post verified.

<p align="center">
  <a href="LICENSE"><img src="docs/badges/license.svg" alt="license: Apache-2.0"></a>
  <a href="#quickstart"><img src="docs/badges/build.svg" alt="tests: 333 passing"></a>
  <a href="AUDIT.md"><img src="docs/badges/security-audit.svg" alt="security audit: CLEAN_PASS"></a>
</p>

![Cavalier modular dark cockpit architecture](docs/assets/cavalier-hero.jpg)

**Cavalier is a custom fork of [Nod](https://github.com/n8n-io/nod) combining a hardened local agent runtime with the 5-bay Optical Holo v73 / Mission Control cockpit (Cavalier v1.9), sequential verified reply-chain publisher, 10-check voice/AI-slop/claims preflight, and quiet daily metrics engine.**

[For AI agents](#for-ai-agents) · [How it works](HOW-IT-WORKS.md) · [Architecture](#architecture) · [Quickstart](#quickstart) · [Security notes](docs/SECURITY.md) · [Security audit](AUDIT.md)

## Features

- **5-bay Optical Holo v73 cockpit (`cavalier/ui/`, Cavalier v1.9):** **1 Chat | 2 Social | 3 Projects | 4 Fleet | 5 Deck** with default Optical Holo 3D Stage (Mission Classic toggle), 4 instant-swap themes (**Optical Holo** default, **Nocturne Velvet**, **Obsidian Slate**, **Midnight Amber**), unified `css/tokens.css`, `?v=73` ES modules, `sw.js` (`cavalier-mfd-v73`), PIN lock gate, persistent Approvals drawer, and mobile thumb dock (`<= 768px`, `0px` horizontal overflow).
- **Rich social and spatial workflows:** Tinder Swipe Deck for triaging mentions, Visual Thread Rail with reordering, A/B Diff Comparator, Media Lightbox, X Article `5:2` (`1500x600`) Studio mode with `#` single-H1 mobile heading indicator, and 3D Spatial Fleet and Memory stages (Three.js MIT, with 2D/3D toggle).
- **10-check voice, AI-slop, and claims preflight inspector:** Flags typographic dashes, secret/IP/path leaks, AI-disclosure tags, synthetic template phrasing, unbacked numeric claims, X single `16:9` media rules, bug-art misuse, and X Article `5:2` cover / heading checks before operator approval.
- **Sequential verified 1-by-1 reply-chain publisher (`/api/x/publish-reply-chain`):** Replaces fragile multi-box thread composers with hop-by-hop verified reply chains, atomic text insertion, media-ready polling (up to 90s), live status URL capture per hop, and stop-without-rewording receipts on rejection.
- **Quiet Daily Metrics tab and logger:** Read-only X, GitHub, and Hugging Face snapshots persisted in SQLite with `"unavailable"` honesty (never guessing or carrying forward stale values) and milestone-only alerts.
- **20,900+ runtime Python lines, zero mandatory core deps:** Pure Python 3.12+ stdlib across `cavalier/core`, `cavalier/console`, and `cavalier/bridge` (zero stubs); `playwright` is an optional extra loaded lazily only when browser automation runs.
- **Agent Capabilities Row:** Unified mode bar, slash commands, `@` context chips, Paste-a-URL ingest, premise challenge cards, tool provenance timeline, docked living dossier (`CASE-<id>`), and bounded probe budget gauge.
- **3D Optical Holo Radar + Diffuser Wake-on-LAN Controls:** Sleeping WoL rigs render as amber-rimmed dormant nodes on the 3D Holo Radar (`0px` overlap). Clicking any node opens a **Holo Node Action Card** with reason-logged `Wake Rig (WoL)`, `Hold Awake 60m` leases, `Release Lease`, and graceful non-forced `Graceful Sleep` (no cold-shutdown exposure, MAC/LAN IP scrubbed), plus a Power & Wake-on-LAN strip and audit log in **4 Fleet**.
- **CLI Agent Mission Runner + Living Dossier Deep Dive:** Dispatch catalog-registered local CLI agents in `Read-Only Deep Dive` (attachable to any Living Dossier via `case_id`) or `Isolated Worktree Patch` (ephemeral `git worktree`) mode from **5 Deck -> Runs & Dispatch** using `shell=False`, strict workspace containment, secret redaction, bounded `git diff` receipts, optional `Auto-Wake GPU`, and HALT `423` / PIN-only enforcement. Includes `/wake` and `/cli` slash commands in **1 Chat**.
- **Operations & Attention + Thermal Guard (`brief.ops`):** Right-wing morning digest surfacing waiting approvals, staged dossiers, recent receipts, and fleet `thermal_guard` warnings alongside `O_NOFOLLOW`-verified receipt artifact previews.
- **GitHub Automations, Living Dossiers & PR Review Checklist:** Quiet `NO_REPLY` heartbeat sweeps over standing runbooks, `All`/`OPEN`/`STAGED`/`APPROVED` dossier filter chips, deterministic `pr_checklist` cards, **Zero-Write Heartbeat Simulator** (`simulate_runbook` / `dry_run`), **Receipt/Case Compare modal** (`/api/automations/compare`), related earlier cases, byte-bound SHA-256 approval digests, and replay-gated learned rules.
- **Unified Command Palette (fail-closed `nav_only === true`):** `GET /api/palette/index` searches `CASE`, `COUNCIL`, `RCPT`, `RUNBOOK`, `NODE`, and `SKILL` entries with strict boolean `nav_only === true` enforcement at both ingestion and activation (mouse click and Enter).
- **Hardened Nod runtime + externalized config:** Fail-closed MCP read allowlisting (`NOD_TRUSTED_LOOPBACK_MCP_SERVICES`), fail-closed HALT gating (`CAVALIER_HALT_DB_PATH` / `CAVALIER_HALT_FILE`), `realpathSync` workspace containment, `runtime.env` + `persona.json` externalization, read-only `NOD_EXTRA_SKILLS_DIRS`, and an **11-skill generic public suite** under `skills/`.

## For AI agents

Agents integrate through the loopback MCP bridge (`cavalier/bridge/server.py`) or the authenticated REST console (`cavalier/console/server.py`). Never bypass operator approval gates or attempt direct outbound writes outside the bridge.

- **Auth handshake:** Send `Authorization: Bearer <token>` loaded from your configured `0600` token file (verified via `timingSafeEqual` / `hmac.compare_digest`). Separate operator tokens gate privileged actions. Console browser endpoints require PIN session auth.
- **HALT contract:** When HALT is active (or unreadable when configured), mutation routes return `HTTP 423 Locked` and Nod scheduled tasks fail closed.
- **Token-split MCP surface:** Exposes **8 compact `cavalier_*` facade tools** by default (`token_split=true`) plus **52+ legacy MCP tools** for backward compatibility.
- **Base endpoints (loopback defaults):**
  - Nod runtime: `http://127.0.0.1:5840` (override via `CAVALIER_NOD_URL`)
  - Cavalier bridge / MCP: `http://127.0.0.1:5843` (override via `CAVALIER_BRIDGE_PORT`)
  - Cavalier console UI and API: `http://127.0.0.1:5845` (override via `CAVALIER_MFD_PORT`)

| MCP Tool | Scope | Key Actions |
| --- | --- | --- |
| `cavalier_social` | Drafts, threads, articles, metrics | `stage_article`, `metrics_summary`, `metrics_snapshot`, preflight checks, queue draft |
| `cavalier_hud` | Console status and notifications | Read-only status, vitals, badges, health summary |
| `cavalier_code` | GitHub triage (approval-gated) | List repos/issues/PRs, audit checklist, stage reply draft |
| `cavalier_fleet` | Fleet health, WoL power, CLI agents | Read-only `power_status`, `power_audit`, `cli_catalog`, `cli_runs`, `cli_run_get` plus existing status/worker/job reads (`power_wake`/`lease`/`unpin`/`sleep`, `cli_dispatch`/`cancel` fail closed) |
| `cavalier_hunts` | Local tracked watchlists | Read-only watchlist inspection and draft staging |
| `cavalier_focus` | Pacing and daily planning | Read-only goals, Shaker window, time-boxed override |
| `cavalier_arena` | Evaluation and comparison runs | Read-only run summaries and benchmark views |
| `cavalier_automations` | GitHub heartbeats and living dossiers | Read-only `list_runbooks`, `list_cases`, `get_case`, `list_rules` (mutating/staging actions require Trust + approval) |

For multi-action facade tools in Nod (`streamline_*`, `cavalier_*`), fast-path read classification requires **both** explicit opt-in via `NOD_TRUSTED_LOOPBACK_MCP_SERVICES` **and** a non-empty `input.action` inside the verified read-only set. Empty or missing actions always go through full Trust evaluation.

## Architecture

```mermaid
flowchart LR
    Op["Operator Browser (1440x900 / 390x844)"] -->|"HTTPS via reverse proxy"| Console["Cavalier Console (Cavalier v1.9 / Optical Holo v73, 127.0.0.1:5845)"]
    Console --> DB["SQLite State + Metrics (cavalier.db)"]
    Console --> Core["Core Safety Engine (preflight, shaker, halt, metrics)"]
    Console -->|"Parallel loopback fetch"| Nod["Hardened Nod Runtime (src/server, 127.0.0.1:5840)"]
    Nod --> Skills["Public skills/ + NOD_EXTRA_SKILLS_DIRS"]
    Nod -->|"Timing-safe bearer + Trust gate"| Bridge["Cavalier Bridge / MCP (8 facade + 52+ legacy, 127.0.0.1:5843)"]
    Bridge -->|"Lazy Playwright (optional)"| XChain["Verified 1-by-1 Reply Chain (/api/x/publish-reply-chain)"]
    Bridge -->|"O_NOFOLLOW + --body= guard"| OSS["GitHub / HF Staging"]
```

Persona configuration (`CAVALIER_PERSONA_FILE`), `runtime.env`, and private operator skills stay completely outside the repository and mount read-only at runtime.

## Screenshots

Public captures are pixel-audited, metadata-stripped PNGs (`meta_chunks=[]`) captured from **Optical Holo v73** using synthetic `@demo_builder` mock data (zero real user, X, host, MAC, or LAN IP data). See [docs/CAPTURES.md](docs/CAPTURES.md) and [AUDIT.md](AUDIT.md) for verification receipts.

| Optical Holo v73 Stage & Ops Wing (`1440x900`) | Unified Command Palette (`1440x900`) |
| --- | --- |
| ![Optical Holo v73 Stage and Operations Wing synthetic capture](docs/captures/holo-stage-ops-v73.png) | ![Optical Holo v73 Unified Command Palette capture](docs/captures/holo-command-palette-v73.png) |

| Automations Chips, Simulator & Checklist (`1440x900`) |
| --- |
| ![Optical Holo v73 Automations filter chips and simulator capture](docs/captures/holo-compare-sim-v73.png) |

Earlier Optical Holo v66 and v61/v62 captures remain archived under [docs/captures/](docs/captures/).

## Quickstart

### 1. Copy and edit the synthetic persona template

```sh
cp cavalier/config/persona.example.json ~/.config/cavalier/persona.json
chmod 600 ~/.config/cavalier/persona.json
```

### 2. Install (optional browser extra for live X automation)

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -e .
# Optional, only if running Playwright browser automation:
# pip install -e ".[browser]"
```

### 3. Run the console, bridge, and Nod locally (loopback only)

```sh
export CAVALIER_PERSONA_FILE="$HOME/.config/cavalier/persona.json"
export CAVALIER_HALT_DB_PATH="$HOME/.local/share/cavalier/cavalier.db"
export NOD_EXTRA_SKILLS_DIRS="$PWD/skills"

# Terminal 1: Cavalier Console (127.0.0.1:5845)
python3 -m cavalier.console

# Terminal 2: Cavalier MCP Bridge (127.0.0.1:5843)
python3 -m cavalier.bridge.server

# Terminal 3: Hardened Nod runtime (127.0.0.1:5840)
CAVALIER_ENV_FILE="$HOME/.config/cavalier/runtime.env" ./scripts/start-cavalier.sh
```

### 4. Run offline verification (`417` Cavalier checks baseline)

```sh
python3 -m py_compile $(find cavalier -name '*.py' | sort)
PYTHONPATH=. python3 -m unittest discover -s cavalier/tests -v
find cavalier/ui -name '*.js' ! -path '*/vendor/*' | xargs -n1 node --check
pnpm run check
```

## Capability status

| Capability | Status | Notes |
| --- | --- | --- |
| 5-bay Optical Holo v73 cockpit (`cavalier/ui/`, v1.9) | Ready (R3 to R7 `CLEAN_PASS`; `94cc7031` pending R9 delta) | Operations & Attention (`brief.ops`), Thermal Guard, Unified Command Palette (fail-closed `nav_only === true`), Zero-Write Simulator, Compare modal, PR Checklist, Case filter chips, WoL radar, CLI Mission Runner |
| 10-check preflight & AI-slop sweep | Ready | Pure Python stdlib, persona-driven receipt verification, `#` single-H1 X Article check |
| Quiet Daily Metrics Logger & tab | Ready | SQLite snapshots, markdown export, `"unavailable"` honesty, milestone-only alerts |
| Sequential verified 1-by-1 reply-chain publisher | Ready (opt-in extra) | `/api/x/publish-reply-chain`, requires `playwright` extra + operator approval |
| 8 compact + 52+ legacy MCP tools (`token_split=true`) | Ready | Includes `cavalier_automations` with strict read-only allowlist (`list_runbooks`, `list_cases`, `get_case`, `list_rules`) |
| 11-skill public suite (`skills/`) | Ready | Adds `fleet-wol-and-cli-dispatch` alongside `task-challenge-and-dossier` and `github-heartbeat-stewardship` |
| GitHub / HF approval-gated staging | Ready | Uses `--body=` guard and `O_NOFOLLOW` regular-file containment |
| Hardened Nod runtime + external skills loader | Ready | Fail-closed MCP Trust, fail-closed HALT, `NOD_EXTRA_SKILLS_DIRS` |
| Autonomous unapproved posting / auto-like | Not built (by design) | Every outbound action requires explicit human approval |
| Cloud telemetry / external badge trackers | Not built (by design) | Zero external tracking URLs or hosted badge embeds |

## Security notes

- Bind all services to `127.0.0.1` behind a TLS-terminating reverse proxy. Never expose raw application ports to untrusted networks.
- Keep `runtime.env`, `CAVALIER_PERSONA_FILE`, token files, and private skill directories at mode `0600` / `0700` outside git.
- Review [docs/SECURITY.md](docs/SECURITY.md) for trust boundaries and private vulnerability reporting, and [AUDIT.md](AUDIT.md) for the security audit record.
- Before pushing any fork commit, run the offline style and hygiene checks in `.github/workflows/ci.yml`.

## License

Licensed under the **Apache License, Version 2.0**. See [LICENSE](LICENSE) and [NOTICE](NOTICE).

- Upstream project: [n8n-io/nod](https://github.com/n8n-io/nod) (Copyright 2026 n8n GmbH, Apache-2.0).
- Repository: [github.com/Gavinbombay/Cavalier](https://github.com/Gavinbombay/Cavalier) (Apache-2.0, custom fork of [n8n-io/nod](https://github.com/n8n-io/nod)).
- 3D Spatial Fleet and Memory stages use Three.js (MIT License, see `cavalier/ui/vendor/THREE-LICENSE.txt`).
