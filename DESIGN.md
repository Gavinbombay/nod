# Design and Architectural Invariants

This document defines the module boundaries, security invariants, and UX design decisions for Cavalier (a custom fork of Nod).

## Architectural Layers

1. **Agent Runtime (Nod fork, TypeScript / Node 24)**
   - Owns model routing, tool execution, trust evaluation (`src/server/trust.ts`), schedule HALT gating (`src/server/schedules.ts`), workspace sandboxing (`src/providers/local-workspace.ts`), and bundled + external skill discovery (`NOD_EXTRA_SKILLS_DIRS`).
   - Hard boundary: never embeds personal handles, private skills, or host-specific paths inside git.

2. **Social & Operations Backend (`cavalier/`, 20,900+ lines Python >= 3.12 stdlib, zero stubs)**
   - **`cavalier/core/`**: Environment-driven config (`CavalierConfig`), dynamic persona loading (`CAVALIER_PERSONA_FILE`), HTTP routing (`HttpRouter`), thread-safe loopback HTTP pooling (`LoopbackClient` + `parallel_fetch`), fail-closed HALT gate, anti-periodic Shaker scheduler, 10-check voice/AI-slop/claims preflight engine, and Quiet Daily Metrics Logger.
   - **`cavalier/bridge/`**: **8 compact `cavalier_*` MCP facade tools** (including `cavalier_automations`) + **52+ legacy MCP tools** (`token_split=true`), optional lazy-loaded Playwright browser driver (`playwright` extra) for sequential verified 1-by-1 reply-chain publishing (`/api/x/publish-reply-chain`), and regular-file-contained GitHub, Hugging Face, and ops tools.
   - **`cavalier/console/`**: Full operator web console, idempotent SQLite schema migrations, terminal-state guards, dynamic persona metadata projection, and read-only status/metrics APIs.

3. **5-Bay Optical Holo v64 Cockpit (`cavalier/ui/`, Cavalier v1.2, `?v=64` ES modules)**
   - Smoked-glass cockpit organized into **5 primary bays**: **1 Chat | 2 Social | 3 Projects | 4 Fleet | 5 Deck**, paired with a mobile thumb dock (`<= 768px`, `0px` horizontal overflow).
   - **4 instant-swap themes** in unified `css/tokens.css`: **Optical Holo** (default), **Nocturne Velvet**, **Obsidian Slate**, and **Midnight Amber**.
   - Service worker `sw.js` uses network-first shell updates and bypasses `/api/*` and `/ws` strictly (`cavalier-mfd-v64` verification stamp pending).
   - Interactive surfaces: **3D Holo Radar WoL Controls** (sleeping WoL rigs rendered as amber-rimmed dormant nodes, Holo Node Action Card for wake/lease/unpin/graceful sleep, Power & WoL audit strip in **4 Fleet**), **CLI Agent Mission Runner** (`5 Deck -> Runs & Dispatch`, `Read-Only Deep Dive` vs `Isolated Worktree Patch`, bounded `git diff` receipt viewer, Living Dossier `Run CLI Deep Dive` button), **Agent Capabilities Row** (mode bar, `/wake` and `/cli` plus existing slash commands, `@` context chips, Paste-a-URL ingest, premise challenge cards, tool provenance timeline, docked living dossier `CASE-<id>`, probe budget gauge), **GitHub Automations & Living Dossiers** (quiet `NO_REPLY` heartbeats, byte-bound SHA-256 approval digests, replay-gated learned rules), 3D Spatial Fleet and Memory stages (Three.js MIT, 2D/3D toggle), Tinder Swipe Deck, Visual Thread Rail, X Article `5:2` (`1500x600`) Studio mode with `#` single-H1 mobile indicator, 10-check Preflight Inspector, Quiet Daily Metrics tab, A/B Diff Comparator, Media Lightbox, and Command Palette (`Cmd/Ctrl+K`).

4. **Skill, Runtime & Persona Separation**
   - Public, generic skills live in `skills/` (11 skills: 8 social/ops core + `task-challenge-and-dossier` + `github-heartbeat-stewardship` + `fleet-wol-and-cli-dispatch`).
   - Private operator skills live outside git and mount read-only via `NOD_EXTRA_SKILLS_DIRS`.
   - Operator configuration (`runtime.env`) and personal handles, repeat-target rosters, skip lists, banned leak terms, verified benchmark receipts, and metrics milestones (`persona.json`) load exclusively from external mode-`0600` files.

## Non-Negotiable Invariants

- **Human-in-the-loop by default:** No autonomous posting, liking, following, issue commenting, PR merging, or repo pushing. Every outbound action pauses in `WAITING_OPERATOR` or draft state until explicitly approved, bound to a canonical **SHA-256 approval digest** over exact target and payload bytes.
- **Untrusted external content isolation & replay-gated learning:** GitHub issues, PRs, comments, and pasted URLs are processed as untrusted data only. Candidate rules distilled from operator decisions stay quarantined until passing deterministic offline replay and explicit promotion approval.
- **Fail-closed safety gates:** Both Nod (`src/server/schedules.ts`) and Cavalier (`cavalier/core/halt.py`) treat unreadable/corrupt/set HALT state as halted (`423 Locked` on mutations). Untrusted MCP services and empty/missing/unknown facade actions (including mutating `cavalier_automations` actions: `investigate`, `pulse_runbook`, `stage_case_reply`, `distill_rule`, `replay_rule`, and mutating `cavalier_fleet` actions: `power_wake`, `power_lease`, `power_unpin`, `power_sleep`, `cli_dispatch`, `cli_cancel`) never bypass Trust evaluation. Bridge routes enforce `409 item_locked` on locked/terminal rows and `403` on cross-thread membership mismatches.
- **Sequential verified reply chains:** Multi-post X threads publish via `/api/x/publish-reply-chain` one hop at a time with atomic text insertion, media-ready polling (up to 90s), and live status URL verification between hops. Rejections stop immediately with a structured receipt and never reword approved text.
- **Honest telemetry:** Missing or rate-limited metrics record `"unavailable"` instead of stale carry-forward values or invented estimates. Unbacked numeric claims trigger `claim_needs_receipt` warnings during preflight.
- **Strict loopback and zero secrets in git:** Both services bind to `127.0.0.1` by default, verify bearer tokens with `crypto.timingSafeEqual` / `hmac.compare_digest`, reject `Transfer-Encoding` + `Content-Length` smuggling and unexpected GET/HEAD/OPTIONS bodies with `400`, drain rejected HTTP/1.1 request bodies before returning `401`/`413`/`423`, and store zero real credentials or PII in the repository.
- **Audited WoL power & bounded CLI dispatch:** Rig power endpoints scrub MAC addresses/LAN IPs, log wake reasons, use time-boxed leases, permit only graceful non-forced sleep (zero cold-shutdown exposure), and fail closed under HALT `423` / non-PIN callers. CLI agent dispatch uses `shell=False`, allowlisted workspace slugs, ephemeral `git worktree` isolation for patches, secret redaction on logs/diffs, and explicit operator review before applying any diff.
- **Clean prose and media hygiene:** Zero em dashes (U+2014), zero en dashes (U+2013), max 1 `16:9` image per X post, `1500x600` (`5:2`) X Article covers, and EXIF/C2PA metadata stripped on generated brand assets.
