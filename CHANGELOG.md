# Changelog

All notable changes to this fork are documented in this file.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and versions adhere to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased] - Cavalier v1.2 (Optical Holo v64)

### Added
- **Diffuser Wake-on-LAN Radar Controls (`cavalier/ui/`, `/api/fleet/power*`)**: sleeping WoL rigs displayed as amber-rimmed dormant nodes on the 3D Optical Holo Radar with a **Holo Node Action Card** (`Wake Rig (WoL)` with reason pills, `Hold Awake 60m` lease, `Release Lease`, `Graceful Sleep`, zero cold-shutdown exposure, MAC/LAN IP scrubbed), plus a Power & Wake-on-LAN strip and sanitized audit log in `4 Fleet`.
- **CLI Agent Mission Runner (`cavalier/ui/js/cli-agents-panel.js`, `/api/cli-agents/*`)**: catalog-driven mission launcher in `5 Deck -> Runs & Dispatch` supporting `Read-Only Deep Dive` (attachable to Living Dossiers via `case_id` / `Run CLI Deep Dive` button) and ephemeral `Isolated Worktree Patch` modes, `shell=False`, strict workspace containment, optional `Auto-Wake GPU`, secret redaction, sanitized logs, bounded `git diff` receipt viewer, and cancellation (`PIN`-only, HALT `423`).
- **`/wake` and `/cli` slash commands** in `1 Chat` autocomplete with safe WoL confirmation cards.
- **Expanded `cavalier_fleet` Trust allowlist (`src/server/trust.ts`)**: read-only `power_status`, `power_audit`, `cli_catalog`, `cli_runs`, `cli_run_get` allowlisted alongside existing safe fleet reads; mutating actions (`power_wake`, `power_lease`, `power_unpin`, `power_sleep`, `cli_dispatch`, `cli_cancel`) fail closed.
- **11th public reusable skill (`skills/fleet-wol-and-cli-dispatch/SKILL.md`)**: generic, PII-free guide covering Wake-on-LAN GPU power orchestration and bounded CLI agent dispatch.

### Changed
- Synced `README.md`, `HOW-IT-WORKS.md`, `DESIGN.md`, `CHANGELOG.md`, and `docs/CAPTURES.md` for Cavalier v1.2 / Optical Holo v64 (final v64 test counts, service worker stamp, and audited runtime `c21bc375` (`CLEAN_PASS`) verifier and security auditor closeout).

## [Unreleased] - Mission Control v62

### Added
- **Agent Capabilities Row (`cavalier/ui/`)**: mode bar, slash commands, `@` context chips, Paste-a-URL ingest, premise challenge cards, tool provenance timeline, docked living dossier (`CASE-<id>`), and bounded probe budget gauge.
- **GitHub Automations & Living Dossiers**: quiet `NO_REPLY` heartbeat sweeps over standing runbooks, duplicate suppression, untrusted external content isolation, byte-bound SHA-256 approval digests, and deterministic replay promotion gate for learned rules.
- **8th compact MCP facade (`cavalier_automations`)**: read-only Trust allowlist scoped strictly to `list_runbooks`, `list_cases`, `get_case`, and `list_rules` (mutating/staging/active actions fail closed and require Trust + operator approval).
- **2 new public reusable skills (`skills/`, now 10 total)**:
  - `skills/task-challenge-and-dossier/SKILL.md`: premise challenge, counterexample check, `NO_REPLY` option, bounded 3-pass investigation room, living `CASE-<id>` dossier, temporal diff re-verification, and SHA-256 approval digest binding.
  - `skills/github-heartbeat-stewardship/SKILL.md`: quiet `NO_REPLY` heartbeats, standing runbooks, duplicate detection, untrusted external content isolation, closed learning loop with deterministic replay gate, and fail-closed human approval + HALT.

### Changed
- Updated `README.md`, `HOW-IT-WORKS.md`, `DESIGN.md`, `CHANGELOG.md`, `docs/CAPTURES.md`, and `AUDIT.md` for Optical Holo v63 / v63b (Mission Control toggle) (`287` passing offline tests: `265` Python + `22` Nod TypeScript; runtime `d2c8ddd3` `CLEAN_PASS`).

## [1.0.0] - 2026-12-24

Maintained by Gavinbombay (`https://github.com/Gavinbombay/Cavalier`), custom fork of `n8n-io/nod` (`v0.10.13`, base `47407008`).

### Added
- **Full-parity `cavalier/` Python package** (20,902 lines, Python >= 3.12, pure stdlib core with optional `playwright` extra for browser automation):
  - `cavalier/core/`: env-driven `CavalierConfig` and `load_persona()`, declarative `HttpRouter` with HTTP/1.1 body draining and strict security headers, thread-safe `LoopbackClient` with `parallel_fetch()`, fail-closed SQLite/flag `halt` manager, timezone-aware anti-periodic `shaker` scheduler, 10-check voice/claims/AI-slop `preflight` engine, and `metrics` Quiet Daily Metrics Logger with `unavailable` honesty and milestone-only alerts.
  - `cavalier/bridge/`: lazy-loaded Playwright `chrome_driver` implementing sequential verified 1-by-1 reply-chain thread publishing (`publish_thread`), regular-file-contained GitHub/HF/Ops tools with `--body=` flag-injection protection, and 7 compact `cavalier_*` MCP facade tools plus 52+ legacy tools (`token_split=true`).
  - `cavalier/console/`: full Cavalier operator console preserving SQLite schema compatibility with idempotent migrations, dynamic `CAVALIER_PERSONA_FILE` loading, and `/api/social/metrics*` endpoints.
- **5-Bay Mission Control v61 Smoked-Glass Cockpit (`cavalier/ui/`)**: `1 Chat | 2 Social | 3 Projects | 4 Fleet | 5 Deck` with 4 themes (`Optical Holo`, `Nocturne Velvet`, `Obsidian Slate`, `Midnight Amber`), unified `css/tokens.css`, 46/46 `?v=58` ES modules, `sw.js` (`cavalier-mfd-v61`), `touch-action: manipulation` and `16px` mobile inputs, PIN lock gate, top safety/HALT/Shaker bar, persistent Approvals drawer, Command Palette (`Cmd/Ctrl+K`), Tinder Swipe Deck, Visual Thread Rail, A/B Diff Comparator, Media Lightbox, X Article `5:2` Studio mode, 10-check Preflight Inspector, Quiet Daily Metrics tab, and 3D Spatial Fleet/Memory stages (Three.js MIT).
- **8-Skill Public Social Engagement Suite (`skills/`)**: hardware-agnostic, PII-free skills covering voice/claims gating, AI-slop sweeping, sequential reply-chain publishing, X discovery playbooks, X Article Studio (`5:2` cover + `#` mobile headings), quiet metrics logging, OSS stewardship/repo design, and verify-before-reporting discipline.
- **External Skill Loader (`NOD_EXTRA_SKILLS_DIRS`)** in Nod runtime so operators keep private skills and personas completely outside git.
- **Storefront docs, custom zero-text brand assets, local SVG badges, and offline-safe CI** (`.github/workflows/ci.yml`).

### Changed
- Replaced multi-box X `+` / `Post all` thread composer with sequential verified reply-chain publishing (atomic paste, media-ready wait, live URL capture per hop, stop without rewording on rejection).
- Replaced hardcoded operator handles, rosters, skip lists, and benchmark receipts with dynamic `CAVALIER_PERSONA_FILE` JSON loading (`cavalier/config/persona.example.json` ships as a clean synthetic template).
- Replaced plain shell startup scripts with env-driven `scripts/start-cavalier.sh` and `scripts/stdio-mcp-http-bridge.mjs` using timing-safe bearer auth.

### Security
- Removed bare tool-name read-only MCP bypass in `src/server/trust.ts`; fast-path read classification now requires explicit `NOD_TRUSTED_LOOPBACK_MCP_SERVICES` opt-in and a verified non-empty read-only `input.action` for multi-action facade tools (fail-closed).
- Hardened `src/server/schedules.ts` HALT check to remove hardcoded paths and fail closed (`return true`) whenever a configured `CAVALIER_HALT_DB_PATH` or `CAVALIER_HALT_FILE` is halted, unreadable, or corrupt.
- Hardened `src/providers/local-workspace.ts` with `realpathSync` symlink containment, regular-file checks, strict allowlist env propagation, and configurable `NOD_WORKSPACE_EXTRA_PATH`.
- Enforced `O_NOFOLLOW | O_NONBLOCK` regular-file containment and `--body=` CLI guards on outbound GitHub/HF bridge actions.
- Remediated all 19 audit findings (`SEC-01..SEC-09` and `PARITY-SEC-01..PARITY-SEC-10`) across HTTP framing/GET-body rejection, bridge `409 item_locked` and `403 thread_membership_mismatch` guards, strict basename-only `media_path` validation, fail-closed LAYA safety checks, DOM XSS escaping, `O_NOFOLLOW` containment, and `crew-scan.py` `namegrep: 0` hygiene.
