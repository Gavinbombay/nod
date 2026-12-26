---
name: fleet-wol-and-cli-dispatch
description: "Use when orchestrating Wake-on-LAN GPU power states (reason-logged wake, lease holds, graceful non-forced sleep, no cold-shutdown exposure) or dispatching bounded local CLI agent missions (shell=False, strict workspace containment, read-only vs ephemeral git worktree diffs, secret redaction, HALT 423, operator PIN-only)."
---

# Fleet Wake-on-LAN and CLI Agent Dispatch

Manage dormant compute rigs cleanly via audited Wake-on-LAN power orchestration and run bounded local CLI coding or audit missions inside strict workspace containment, with zero cold-shutdown exposure, mandatory secret redaction, and fail-closed operator controls.

## Scope Boundary

- **Owns:** Read-only power state and audit inspection, reason-logged Wake-on-LAN wakes, time-boxed wake leases, graceful non-forced idle sleep requests, bounded CLI agent mission dispatch (`Read-Only Deep Dive` or `Isolated Worktree Patch`), bounded `git diff` receipt review, and run cancellation.
- **Out of scope:** Cold shutdown (`poweroff` / forced kill), unauthenticated or background wakes without a logged reason, arbitrary shell command execution, mutating primary checkouts in place, or bypassing HALT / operator PIN gates.

## Guardrails

- **Operator PIN-only and HALT `423` fail-closed.** Every power mutation (`wake`, `wake-for-job`, `lease`, `unpin`, `sleep`) and every CLI mission mutation (`dispatch`, `cancel`) requires authenticated operator approval and fails closed with `HTTP 423 Locked` whenever HALT is active, missing, or unreadable.
- **Scrub MAC addresses and LAN IPs.** Never echo raw MAC addresses, broadcast targets, RFC1918 LAN IPs, or private network routes in UI cards, public logs, audit exports, or agent responses. Reference rigs strictly by logical node slug.
- **No cold-shutdown exposure.** Expose only Wake-on-LAN (`wol_s5`), time-boxed awake leases, lease release, and **graceful non-forced sleep** that yields to active GPU jobs or interactive sessions. Never wire hard power-off or forced process termination into remote power endpoints.
- **Always execute with `shell=False`.** Build explicit argv arrays from catalog-validated binaries and flags. Reject shell metacharacters, unvalidated flags, or free-form command overrides.
- **Strict workspace containment.** Resolve target workspaces against an explicit allowlist of registered repository slugs using realpath containment. Reject `..` traversal, escaping symlinks, and unregistered paths.
- **Redact secrets from logs and diffs.** Strip tokens, API keys, bearer headers, private paths, and sensitive environment variables from CLI stdout/stderr streams and diff receipts before persistence or rendering.
- **Zero em dashes, zero en dashes, zero secrets, zero personal names/handles.**

## 1. Wake-on-LAN GPU Power Orchestration

Track each rig's declared power policy (`wol_s5`, `manual`, `opportunistic`) and live transition state (`sleeping -> waking -> idle -> busy`):

1. **Read-only inspection first:** Query current power state and recent sanitized audit entries before sending any magic packet. Keep sleeping rigs visible on the operator radar in a distinct dormant state.
2. **Reason-logged wake:** Require an explicit reason tag (for example `Interactive session`, `Media/Music job`, `Benchmark`, or a linked run/job identifier) and record timestamp, caller, logical node slug, and reason before waking.
3. **Time-boxed lease holds:** Acquire explicit leases (for example `60m`) when interactive sessions or multi-step jobs depend on a rig staying awake. Never allow indefinite unexpiring pins.
4. **Release before sleep:** Release held leases explicitly when work ends (`unpin`). Request **graceful non-forced sleep** only when active jobs and leases are zero; refuse to interrupt running workloads.

## 2. Bounded CLI Agent Dispatch

Run catalog-registered CLI agents (audit, architecture review, inspect, capability probe) inside strict guardrails:

1. **Catalog selection only:** Choose an agent ID from the read-only catalog (`cli_catalog`) and a registered workspace slug. Never accept arbitrary binary paths or raw shell strings.
2. **Two explicit execution profiles:**
   - **`Read-Only Deep Dive`:** Runs with no write access to repository files; suited for audits, issue investigations, and Living Dossier (`CASE-<id>`) deep dives linked by `case_id`.
   - **`Isolated Worktree Patch`:** Spawns an ephemeral `git worktree` isolated from the primary working branch so proposed edits never pollute live checkouts or running services.
3. **Optional `Auto-Wake GPU`:** When explicitly enabled by the operator and HALT is clear, trigger a reason-logged lease wake tied to the run ID before launching; release the lease when the run finishes or cancels.
4. **Bounded runtime and receipts:** Enforce hard walltime and output byte caps, redact secrets on ingest, expose sanitized live logs and a bounded `git diff` receipt viewer, and support clean operator cancellation (`cli_cancel`).
5. **Human review before applying patches:** Never auto-commit, auto-merge, or push worktree diffs. Review the bounded diff receipt explicitly and apply changes through normal operator-approved workflows.

## 3. MCP Trust Boundary (`cavalier_fleet`)

Split fleet actions strictly along read versus mutate lines:

- **Allowlisted read-only actions:** `power_status`, `power_audit`, `cli_catalog`, `cli_runs`, `cli_run_get` (plus existing fleet status/worker/job reads).
- **Mutating/active actions (fail closed, require Trust + operator approval):** `power_wake`, `power_lease`, `power_unpin`, `power_sleep`, `cli_dispatch`, `cli_cancel`.
- Missing, empty, non-string, or unknown actions always fail closed and route through full Trust evaluation.

## 4. `Idempotency-Key` Fleet Job Receipts

Every dispatched fleet job and probe carrying a side effect uses an explicit `Idempotency-Key` header and persists a durable receipt before assuming outcome:

- **Three explicit receipt states:**
  - `accepted`: Remote loopback target confirmed receipt (`HTTP < 400`).
  - `rejected`: Target definitively refused the request (`HTTP 4xx`, never auto-retried blindly).
  - `outcome_unknown`: Network timeout, disconnect, or `HTTP 5xx` left delivery ambiguous.
- **Reconcile before retrying:** For any `outcome_unknown` receipt, call the read-only `/check` reconciliation endpoint to inspect actual target state before deciding whether to re-submit. Never blind-retry a mutation that may already be running.
- **Redirect and loopback safety:** Refuse non-loopback targets and block 3xx redirects when probing or reconciling fleet receipts.

## 5. Systemd `ReadWritePaths` Note for Codex CLI Lanes

When running hardened systemd services (`ProtectSystem=strict`), grant Codex CLI lanes only the exact writable directories they need via `ReadWritePaths=` (for example the lane's isolated `CODEX_HOME` state directory and ephemeral `git worktree` root). Never disable `ProtectSystem=strict` globally or expose unrelated repository/config roots as writable.

## 6. 2-Wave Blinded Adversarial Council (`COUNCIL-<hex>`)

For high-stakes decisions, security reviews, or contested architecture changes, run a structured 2-wave council tracked under a unique `COUNCIL-<hex>` ID:

- **`auto_execute=False` always:** Enforce `auto_execute=False` server-side regardless of caller input. A council advises; it never mutates files, dispatches jobs, posts publicly, or merges patches on its own.
- **Wave 1 (Independent Blinded Pass):** Run two independent reviewers on the same bounded target without showing either reviewer the other's output, preventing anchoring bias.
- **Wave 2 (Adversarial Synthesis):** Compare agreements, disagreements, and blind spots side by side, attaching redacted evidence excerpts and explicit severity/risk trade-offs.
- **Operator verdict required:** Only the authenticated human operator chooses whether to act on a council synthesis, opening a separate approved mission or draft when warranted.

## 7. Optical Holo v73 Operational Parity Features

Coordinate WoL/CLI work cleanly alongside the v73 read-only inspection and triage surfaces:

- **`GET /api/palette/index` (fail-closed `nav_only === true`):** Bounded read-only index across `CASE`, `COUNCIL`, `RCPT`, `RUNBOOK`, `NODE`, and `SKILL` items. Every entry is strictly navigation-only; clients must drop any dynamic item lacking strict boolean `nav_only === true` at both ingestion and activation.
- **`simulate_runbook` (`POST /api/automations/runbooks/<id>/simulate` / `dry_run=true`):** Zero-write heartbeat preview showing candidate decisions, quiet skips, HALT state, and scrubbed approval digest previews without mutating queues or dispatching outbound calls.
- **`compare` (`GET /api/automations/compare?left=<id>&right=<id>`):** Read-only side-by-side comparison strictly over validated `CASE`, `COUNCIL`, and `RCPT` IDs with scrubbed text output.
- **`pr_checklist`:** Deterministic, scrubbed PR review checklist attached to Living Dossiers (`truncated` warning propagated cleanly when diffs hit byte caps).
- **`brief.ops`:** Morning operations digest consolidating `thermal_guard` status (`ok` / `warn` / `hot`), waiting approvals, staged dossiers, recent receipts, and attention links inside the right context wing.

## 8. Optical Holo v76 Operational Parity Features

- **Honest Fleet Readiness Pill (`readiness`):** Derive node and fleet readiness strictly from bounded, fresh telemetry. Stale or missing samples report `unknown` rather than carrying forward optimistic `ready` badges; VRAM fit evaluates per GPU while power mode and observed state stay distinct.
- **Checksummed Brief Export (`brief.md` + `?format=sha256`):** Export scrubbed Markdown briefs for dossiers (`/api/automations/cases/<id>/brief.md`) and completed councils (`/api/cli-agents/councils/<id>/brief.md`). The companion `?format=sha256` download and `X-Content-SHA256` header match the exact delivered Markdown bytes (`sha256sum <ID>-brief.md`).
- **CLI Mission Templates (`MISSION_TEMPLATES` + `Load into Form`):** Compact preset pills (`Audit Diff`, `Check Tests`, `Fleet Probe`, `Blinded Council`) populate form inputs only and never auto-execute a mission. Replacing a custom prompt requires explicit confirmation before launching.
- **Read-Only Social Queue Audit (`GET /api/social/queue-audit?bucket=all|queue|inbox|scout`):** Zero-write audit reusing `run_preflight()` and `O_NOFOLLOW | O_NONBLOCK` media verification across banked drafts. Surfaces readiness buckets (`ready`, `warning`, `missing_evidence`, `failed`) and sanitized finding chips (`gate`, `field`, `status`, `count`) with zero secret-substring echoes and zero auto-post behavior.

## 9. Optical Holo v78 Queue Audit Remediation Parity

- **Closed `privacy_leak_gate` category allowlist:** Queue Audit findings emit only bounded allowlisted category tokens (`private_ip`, `local_path`, `secret_token_shape`, `mac_address`, `email_addr`, `internal_binary_name`, `persona_banned_term`, `unknown`) and never echo raw secret substrings or banned-term literals.
- **Intersecting Status x Gate filters:** Counts count each draft once per gate, letting operators narrow quickly across `Ready` / `Warning` / `Missing Evidence` / `Failed` intersected with any active gate chip.
- **Static inline remediation guidance & safe checklist copy:** Guidance text comes strictly from static client maps (`GATE_REMEDIATION_GUIDE`, category tips) rendered via `createElement`/`textContent`. `Copy filtered checklist` exports bounded IDs, readiness, gate/field/count tuples, and allowlisted categories with zero mutations and zero auto-post behavior.

## 10. Optical Holo v82 Hygiene Badge & Cache Parity

- **Canonical 4-field SHA-256 hygiene badge (`inspected_sha256`):** Studio binds each displayed hygiene status to the canonical SHA-256 digest of the inspected draft fields. Batch hydration uses sequence guards so older responses never overwrite newer edits; missing entries or hash mismatches fall back honestly to `unknown`.
- **Batch `Flagged` filter chip:** Lets operators isolate drafts with failed, warning, or missing-evidence hygiene states without mutating database records or triggering auto-post.
- **Strict shell cache headers:** `/`, `/index.html`, `/sw.js`, and `/manifest.json` send `Cache-Control: no-cache, no-store, must-revalidate` so edge proxies never serve stale service workers or outdated mobile layouts.

## 11. Optical Holo v85 Preflight Diff & Masked-Overflow Gate

- **Read-only `preflight-diff` (`Compare Gates`):** Compare gate transitions between two drafts using authenticated read-only endpoints with strict draft ID validation, closed privacy category allowlists, zero database writes, monotonically increasing client sequence checks, and `textContent` rendering. Invalidate in-flight requests and close the modal on lock events.
- **Mobile CSS Grid `minmax(0,1fr)` & recursive masked-overflow gate:** Scope mobile width clamps strictly under `@media (max-width: 899px)` (and `640px`/`440px` refinements) so `>= 900px` desktop Optical Holo Stage geometry remains unchanged. Verify `0` inner horizontal overflow offenders recursively across `Projects`, `Automations`, `Fleet`, `Deck`, and `Studio` at `320x667`, `390x844`, and `899x900`.

## 12. Optical Holo v88 Runway, Schedule Audit & Preflight Parity

- **Cached-only `fleet/runway`:** Evaluate per-GPU VRAM fit without summing across cards, derive readiness strictly from cached telemetry (`stale` -> `unknown`), send `0` WoL packets, and perform `0` DB writes.
- **DST-safe `schedule-preview` & UTC-epoch `schedule-audit`:** Compute `America/St_Johns` cron slots cleanly across DST folds (`fold=0/1`), compare recorded pulses as UTC epochs with one pulse consumed per expected slot, distinguish `quiet_suppressed` and `halted_suppressed` from `missed`, and select strictly allowlisted `automation_pulses` columns (`id`, `runbook_id`, `outcome`, `created_at`; hard `LIMIT 1024`, slot cap `512`).
- **Hardened `mission-preflight`:** Decouple GPU thermal checks from host CPU package temperature, surface 3-way `GPU: UNKNOWN` honesty when samples are missing/stale, and run a single read-only `git status --porcelain=v1 -b -uall` check without side effects.
