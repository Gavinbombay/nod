# Changelog

All notable changes to this fork are documented in this file.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and versions adhere to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.0.0-cavalier] - 2026-12-24

Maintained by Gavinbombay (`https://github.com/Gavinbombay/nod`).

### Added
- **Unified `cavalier/` Python package** (Python >= 3.12, pure stdlib core with optional `playwright` extra for browser automation):
  - `cavalier/core/`: env-driven `CavalierConfig` and `load_persona()`, declarative `HttpRouter` with HTTP/1.1 body draining and strict security headers, thread-safe `LoopbackClient` with `parallel_fetch()`, fail-closed SQLite/flag `halt` manager, timezone-aware anti-periodic `shaker` scheduler, 10-check voice/claims/AI-slop `preflight` engine, and `metrics` Quiet Daily Metrics Logger with `unavailable` honesty and milestone-only alerts.
  - `cavalier/bridge/`: lazy-loaded Playwright `chrome_driver` implementing sequential verified 1-by-1 reply-chain thread publishing (`publish_thread`), regular-file-contained GitHub/HF/Ops tools with `--body=` flag-injection protection, and compact + legacy MCP facade.
  - `cavalier/console/`: full Cavalier operator console preserving SQLite schema compatibility with idempotent migrations, dynamic `CAVALIER_PERSONA_FILE` loading, and `/api/social/metrics*` endpoints.
- **4-Workspace Industrial Dark Workbench UI (`cavalier/ui/`)**: `Engage`, `Studio`, `Agent`, and `Operations` workspaces with 3 dark themes (`Obsidian Carbon`, `Midnight Slate`, `Warm Graphite`), PIN lock gate, top safety/HALT/Shaker bar, persistent Approvals drawer, Command Palette (`Cmd/Ctrl+K`), opt-in lazy 3D Topology view (Three.js MIT), and zero `!important` layout hacks.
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
- Enforced loopback-only defaults, timing-safe bearer token checks, PIN lockout rate limiting, strict CSP (`default-src 'self'`), and DOM XSS escaping in `cavalier/ui/`.
