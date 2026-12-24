# Design and Architectural Invariants

This document defines the module boundaries, security invariants, and UX design decisions for Cavalier Workbench on Nod.

## Architectural Layers

1. **Agent Runtime (Nod fork, TypeScript / Node 24)**
   - Owns model routing, tool execution, trust evaluation (`src/server/trust.ts`), schedule HALT gating (`src/server/schedules.ts`), workspace sandboxing (`src/providers/local-workspace.ts`), and bundled + external skill discovery (`NOD_EXTRA_SKILLS_DIRS`).
   - Hard boundary: never embeds personal handles, private skills, or host-specific paths inside git.

2. **Social & Operations Backend (`cavalier/`, Python >= 3.12 stdlib)**
   - **`cavalier/core/`**: Environment-driven config (`CavalierConfig`), dynamic persona loading (`CAVALIER_PERSONA_FILE`), HTTP routing (`HttpRouter`), thread-safe loopback HTTP pooling (`LoopbackClient` + `parallel_fetch`), fail-closed HALT gate, anti-periodic Shaker scheduler, 10-check preflight engine, and Quiet Daily Metrics Logger.
   - **`cavalier/bridge/`**: Optional lazy-loaded Playwright browser driver (`playwright` extra) for sequential verified reply-chain publishing, plus regular-file-contained GitHub, Hugging Face, and ops MCP tools.
   - **`cavalier/console/`**: Local operator web console, idempotent SQLite schema migrations, dynamic persona metadata projection, and read-only status/metrics APIs.

3. **Workbench UI (`cavalier/ui/`, dependency-free ES modules)**
   - Four primary workspaces behind a single 44px top safety bar and collapsible left navigation rail (4-tab bottom dock on `<= 768px` mobile): **Engage**, **Studio**, **Agent**, and **Operations**.
   - Three curated obsidian dark themes (`Obsidian Carbon`, `Midnight Slate`, `Warm Graphite`) defined in `css/tokens.css`.
   - Zero layout `!important` hacks in `css/workbench.css` (< 2,800 lines).
   - 2D-first telemetry; Three.js `3D Topology` modules load strictly on demand via an opt-in toggle.

4. **Skill & Persona Separation**
   - Public, generic skills live in `skills/` (8 skills).
   - Private operator skills live outside git and mount read-only via `NOD_EXTRA_SKILLS_DIRS`.
   - Personal handles, repeat-target rosters, skip lists, banned leak terms, verified benchmark receipts, and metrics milestones load exclusively from `CAVALIER_PERSONA_FILE` (mode `0600`).

## Non-Negotiable Invariants

- **Human-in-the-loop by default:** No autonomous posting, liking, following, issue commenting, PR merging, or repo pushing. Every outbound action pauses in `WAITING_OPERATOR` or draft state until explicitly approved.
- **Fail-closed safety gates:** Both Nod (`src/server/schedules.ts`) and Cavalier (`cavalier/core/halt.py`) treat unreadable/corrupt/set HALT state as halted (`423 Locked` on mutations). Untrusted MCP services and empty facade actions never bypass Trust evaluation.
- **Sequential verified reply chains:** Multi-post X threads publish one hop at a time with atomic text insertion, media-ready polling (up to 90s), and live status URL verification between hops. Rejections stop immediately with a structured receipt and never reword approved text.
- **Honest telemetry:** Missing or rate-limited metrics record `"unavailable"` instead of stale carry-forward values or invented estimates. Unbacked numeric claims trigger `claim_needs_receipt` warnings during preflight.
- **Strict loopback and zero secrets in git:** Both services bind to `127.0.0.1` by default, verify bearer tokens with `crypto.timingSafeEqual` / `hmac.compare_digest`, drain rejected HTTP/1.1 request bodies before sending `401`/`413`/`423` responses, and store zero real credentials or PII in the repository.
- **Clean prose and media hygiene:** Zero em dashes (U+2014), zero en dashes (U+2013), max 1 `16:9` image per X post, `1500x600` (`5:2`) X Article covers, and EXIF/C2PA metadata stripped on generated brand assets.
