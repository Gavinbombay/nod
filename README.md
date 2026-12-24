<p align="center"><img src="docs/assets/cavalier-mark.png" alt="Cavalier mark" width="88"></p>

# Cavalier on Nod

### One workbench. Every post verified.

<p align="center">
  <a href="LICENSE"><img src="docs/badges/license.svg" alt="license: Apache-2.0"></a>
  <a href="#quickstart"><img src="docs/badges/build.svg" alt="tests: pending"></a>
  <a href="AUDIT.md"><img src="docs/badges/security-audit.svg" alt="security audit: PENDING"></a>
</p>

![Cavalier on Nod modular dark workbench architecture](docs/assets/cavalier-hero.jpg)

**A hardened fork of Nod paired with a modular Python console, sequential verified reply-chain publisher, 10-check voice and claims preflight, and quiet metrics workbench.**

[For AI agents](#for-ai-agents) · [How it works](HOW-IT-WORKS.md) · [Architecture](#architecture) · [Quickstart](#quickstart) · [Security notes](docs/SECURITY.md) · [Security audit](AUDIT.md)

## Features

- **Human-gated social workbench (`cavalier/ui/`):** Four focused dark workspaces (**Engage**, **Studio**, **Agent**, **Operations**) with 3 obsidian themes, PIN lock gate, Command Palette (`Cmd/Ctrl+K`), persistent Approvals drawer, and zero autonomous posting.
- **10-check voice, claims, and AI-slop preflight:** Flags typographic dashes, secret/IP/path leaks, AI-disclosure tags, synthetic template phrasing, unbacked numeric claims, X single `16:9` media rules, bug-art misuse, and X Article `5:2` cover / heading checks before approval.
- **Sequential verified reply-chain publishing:** Replaces fragile multi-box thread composers with 1-by-1 verified reply hops, atomic text insertion, media-ready polling (up to 90s), live status URL capture, and stop-without-rewording receipts on rejection.
- **Quiet Daily Metrics Logger:** Read-only X, GitHub, and Hugging Face snapshots persisted in SQLite with `"unavailable"` honesty (never guessing or carrying forward stale values) and milestone-only alerts.
- **Hardened Nod agent runtime:** Fail-closed MCP read allowlisting (`NOD_TRUSTED_LOOPBACK_MCP_SERVICES`), fail-closed HALT gating (`CAVALIER_HALT_DB_PATH` / `CAVALIER_HALT_FILE`), `realpathSync` workspace containment, and read-only external skill loading (`NOD_EXTRA_SKILLS_DIRS`).
- **8-skill public social suite (`skills/`):** Generic, hardware-agnostic, PII-free skills covering voice gating, AI-slop sweeps, reply-chain publishing, discovery cadence, X Article Studio, quiet metrics, OSS stewardship, and verify-before-reporting checks.
- **Zero mandatory runtime deps for core Python:** Pure Python 3.12+ stdlib for console, preflight, routing, Shaker pacing, and metrics; `playwright` is an optional extra loaded lazily only when browser automation runs.

## For AI agents

Agents integrate through the loopback MCP bridge (`cavalier/bridge/server.py`) or the authenticated REST console (`cavalier/console/server.py`). Never bypass operator approval gates or attempt direct outbound writes outside the bridge.

- **Auth handshake:** Send `Authorization: Bearer <token>` loaded from your configured `0600` token file (verified via `timingSafeEqual` / `hmac.compare_digest`). Separate operator tokens gate privileged actions. Console browser endpoints require PIN session auth.
- **HALT contract:** When HALT is active (or unreadable when configured), mutation routes return `HTTP 423 Locked` and Nod scheduled tasks fail closed.
- **Base endpoints (loopback defaults):**
  - Nod runtime: `http://127.0.0.1:5840` (override via `CAVALIER_NOD_URL`)
  - Cavalier bridge / MCP: `http://127.0.0.1:5843` (override via `CAVALIER_BRIDGE_PORT`)
  - Cavalier console UI and API: `http://127.0.0.1:5845` (override via `CAVALIER_MFD_PORT`)

| MCP Tool | Scope | Key Actions |
| --- | --- | --- |
| `cavalier_social` | Drafts, threads, articles, metrics | `stage_article`, `metrics_summary`, `metrics_snapshot`, preflight checks, queue draft |
| `cavalier_hud` | Console status and notifications | Read-only status, vitals, badges, health summary |
| `cavalier_code` | GitHub triage (approval-gated) | List repos/issues/PRs, audit checklist, stage reply draft |
| `cavalier_fleet` | Optional compute/worker health | Read-only worker status and telemetry summary |
| `cavalier_hunts` | Local tracked watchlists | Read-only watchlist inspection and draft staging |
| `cavalier_focus` | Pacing and daily planning | Read-only goals, Shaker window, time-boxed override |

For multi-action facade tools in Nod (`streamline_*`, `cavalier_*`), fast-path read classification requires **both** explicit opt-in via `NOD_TRUSTED_LOOPBACK_MCP_SERVICES` **and** a non-empty `input.action` inside the verified read-only set. Empty or missing actions always go through full Trust evaluation.

## Architecture

```mermaid
flowchart LR
    Op["Operator Browser (1440x900 / 390x844)"] -->|"HTTPS via reverse proxy"| Console["Cavalier Console (cavalier/console, 127.0.0.1:5845)"]
    Console --> DB["SQLite State + Metrics (cavalier.db)"]
    Console --> Core["Core Safety Engine (preflight, shaker, halt, metrics)"]
    Console -->|"Parallel loopback fetch"| Nod["Hardened Nod Runtime (src/server, 127.0.0.1:5840)"]
    Nod --> Skills["Public skills/ + NOD_EXTRA_SKILLS_DIRS"]
    Nod -->|"Timing-safe bearer + Trust gate"| Bridge["Cavalier Bridge / MCP (cavalier/bridge, 127.0.0.1:5843)"]
    Bridge -->|"Lazy Playwright (optional)"| XChain["Verified 1-by-1 Reply Chain"]
    Bridge -->|"O_NOFOLLOW + --body= guard"| OSS["GitHub / HF Staging"]
```

Persona configuration (`CAVALIER_PERSONA_FILE`) and private operator skills stay completely outside the repository and mount read-only at runtime.

## Screenshots

Public captures use a disposable SQLite database and the synthetic `cavalier/config/persona.example.json` profile (zero private accounts or personal data). See [docs/CAPTURES.md](docs/CAPTURES.md) for reproduction details.

| Engage Desk (`1440x900`) | Studio X Article (`1440x900`) |
| --- | --- |
| ![Engage Desk synthetic capture](docs/captures/engage-desk.png) | ![Studio X Article 5:2 capture](docs/captures/studio-article-5x2.png) |

| Studio Reply-Chain (`1440x900`) | Operations 2D (`1440x900`) | Mobile Engage (`390x844`) |
| --- | --- | --- |
| ![Studio reply-chain capture](docs/captures/studio-reply-chain.png) | ![Operations 2D capture](docs/captures/operations-2d.png) | ![Mobile Engage capture](docs/captures/mobile-engage.png) |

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
CAVALIER_ENV_FILE="$HOME/.config/cavalier/nod.env" ./scripts/start-cavalier.sh
```

### 4. Run offline verification

```sh
python3 -m py_compile $(find cavalier -name '*.py' | sort)
PYTHONPATH=. python3 -m unittest discover -s cavalier/tests -v
find cavalier/ui -name '*.js' ! -path '*/vendor/*' | xargs -n1 node --check
pnpm run check
```

## Capability status

| Capability | Status | Notes |
| --- | --- | --- |
| 4-workspace Workbench UI (`cavalier/ui/`) | Ready | 3 dark themes, responsive desktop + mobile, opt-in lazy 3D Topology |
| 10-check preflight & AI-slop sweep | Ready | Pure Python stdlib, persona-driven receipt verification |
| Quiet Daily Metrics Logger | Ready | SQLite snapshots, markdown export, `"unavailable"` honesty, milestone alerts |
| Sequential verified reply-chain publisher | Ready (opt-in extra) | Requires `playwright` extra + operator-approved session |
| GitHub / HF approval-gated staging | Ready | Uses `--body=` guard and `O_NOFOLLOW` regular-file containment |
| Hardened Nod runtime + external skills loader | Ready | Fail-closed MCP Trust, fail-closed HALT, `NOD_EXTRA_SKILLS_DIRS` |
| Autonomous unapproved posting / auto-like | Not built (by design) | Every outbound action requires explicit human approval |
| Cloud telemetry / external badge trackers | Not built (by design) | Zero external tracking URLs or hosted badge embeds |

## Security notes

- Bind all services to `127.0.0.1` behind a TLS-terminating reverse proxy. Never expose raw application ports to untrusted networks.
- Keep `CAVALIER_PERSONA_FILE`, token files, and private skill directories at mode `0600` / `0700` outside git.
- Review [docs/SECURITY.md](docs/SECURITY.md) for trust boundaries and private vulnerability reporting, and [AUDIT.md](AUDIT.md) for the security audit record.
- Before pushing any fork commit, run the offline style and hygiene checks in `.github/workflows/ci.yml`.

## License

Licensed under the **Apache License, Version 2.0**. See [LICENSE](LICENSE) and [NOTICE](NOTICE).

- Upstream project: [n8n-io/nod](https://github.com/n8n-io/nod) (Copyright 2026 n8n GmbH, Apache-2.0).
- Fork repository: [github.com/Gavinbombay/nod](https://github.com/Gavinbombay/nod) (Apache-2.0).
- Opt-in 3D Topology viewer uses Three.js (MIT License, see `cavalier/ui/vendor/THREE-LICENSE.txt`).
