# How Cavalier on Nod Works

A plain-English operator guide covering the mental model, module map, runtime paths, request lifecycle, health checks, logs, and failure modes.

## Mental model

Three cooperating loopback services sit behind one TLS reverse proxy:

1. **Cavalier Console (`cavalier/console`, default `:5845`):** Serves the 4-workspace Workbench UI (`cavalier/ui/`), manages operator PIN sessions, enforces HALT (`HTTP 423`), runs the 10-check preflight engine, stores SQLite state (`cavalier.db`), and logs quiet metrics snapshots.
2. **Hardened Nod Runtime (`src/server`, default `:5840`):** Provides the AI agent loop, model routing, tool trust evaluation, schedule gating, sandboxed local workspace tools, and skill discovery (`skills/` plus optional read-only `NOD_EXTRA_SKILLS_DIRS`).
3. **Cavalier Bridge / MCP (`cavalier/bridge`, default `:5843`):** Exposes the compact 6-tool MCP facade (`cavalier_social`, `cavalier_hud`, `cavalier_code`, `cavalier_fleet`, `cavalier_hunts`, `cavalier_focus`) plus legacy compatibility, optional lazy Playwright reply-chain publishing, and safe GitHub/HF staging.

All personal handles, repeat-target rosters, skip lists, banned leak terms, verified benchmark receipts, and metrics milestones load dynamically from `CAVALIER_PERSONA_FILE`. None of that data lives in git.

## Module map

| Path | Role |
| --- | --- |
| `src/server/trust.ts` | Fail-closed MCP read classification requiring `NOD_TRUSTED_LOOPBACK_MCP_SERVICES` and verified read-only `input.action` |
| `src/server/schedules.ts` | Fail-closed HALT gate reading `CAVALIER_HALT_DB_PATH` or `CAVALIER_HALT_FILE` |
| `src/providers/local-workspace.ts` | Workspace sandboxing with `realpathSync` containment and strict env allowlist |
| `scripts/start-cavalier.sh` | Env-driven launcher for the hardened Nod runtime |
| `scripts/stdio-mcp-http-bridge.mjs` | Stdio-to-HTTP MCP bridge with `crypto.timingSafeEqual` bearer auth |
| `cavalier/core/config.py` | `CavalierConfig.from_env()` and safe `load_persona()` loader |
| `cavalier/core/router.py` | Declarative `HttpRouter` with body draining, CSP/security headers, and JSON errors |
| `cavalier/core/http_pool.py` | Bounded `LoopbackClient` (redirect-safe) and `parallel_fetch()` thread pool |
| `cavalier/core/halt.py` | Shared SQLite/flag fail-closed HALT manager |
| `cavalier/core/shaker.py` | Anti-periodic active-hour scheduler with capped After-Hours Override and `0600` JSONL audit log |
| `cavalier/core/preflight.py` | 10-check voice, leak, AI-slop, claims-receipt, X `16:9`, bug-art, and X Article `5:2` engine |
| `cavalier/core/metrics.py` | Quiet Daily Metrics Logger with `"unavailable"` honesty and milestone-only alerts |
| `cavalier/bridge/chrome_driver.py` | Lazy-loaded Playwright driver with sequential verified 1-by-1 reply-chain publishing |
| `cavalier/bridge/github_tools.py`, `hf_tools.py` | Approval-gated staging using `O_NOFOLLOW | O_NONBLOCK` and `--body=` flag guards |
| `cavalier/console/` | Web console server, idempotent SQLite migrations, modular routes, and UI static serving |
| `cavalier/ui/` | Modular ES frontend (`Engage`, `Studio`, `Agent`, `Operations`) and opt-in lazy Three.js 3D view |
| `skills/` | 8 generic, hardware-agnostic, PII-free public social engagement skills |

## Request lifecycle

1. **Browser -> Console (`:5845`):** Request hits `HttpRouter`. Public shell/health routes return immediately. Protected `/api/*` routes verify the PIN session cookie and check HALT state for mutations. Rejected `401`/`413`/`423` requests drain the HTTP/1.1 body cleanly before responding so reverse-proxy keep-alive connections never desync.
2. **Draft & Preflight:** When the operator edits a post, reply, thread, or X Article in `Engage` or `Studio`, `/api/preflight` runs all 10 checks against the loaded persona rules and receipts and returns expandable PASS/WARN/FAIL LED rows.
3. **Human Approval & Publishing:** Saving a draft or clicking **Queue in Shaker** persists it locally. Nothing goes live until the operator explicitly approves exact text. Multi-post threads execute via `publish_thread` hop by hop: root post URL verified -> hop 2 reply on root URL verified -> hop `k` reply on hop `k-1` verified, pausing non-uniformly between hops.
4. **Metrics Collection:** `POST /api/social/metrics/snapshot` triggers read-only collectors, writes timestamped rows to `metrics_snapshots`, computes deltas from the last confirmed numeric snapshot, marks errors as `"unavailable"`, and emits milestone alerts only when configured thresholds cross.

## Runtime paths and environment variables

| Variable | Purpose | Default |
| --- | --- | --- |
| `CAVALIER_PERSONA_FILE` | Path to `0600` operator persona JSON | Safe empty synthetic defaults |
| `CAVALIER_HALT_DB_PATH` | SQLite DB containing `system_state.halted` | Unset (OSS standalone: not halted) |
| `CAVALIER_HALT_FILE` | Optional flag file (`1` = halted) | Unset |
| `CAVALIER_MFD_PORT` | Console loopback listen port | `5845` |
| `CAVALIER_BRIDGE_PORT` | Bridge/MCP loopback listen port | `5843` |
| `CAVALIER_NOD_URL` | Nod runtime loopback base URL | `http://127.0.0.1:5840` |
| `CAVALIER_UI_DIR` | Static frontend bundle path | `cavalier/ui` |
| `NOD_EXTRA_SKILLS_DIRS` | Colon-separated read-only external skill directories | Unset |
| `NOD_TRUSTED_LOOPBACK_MCP_SERVICES` | Comma-separated MCP services eligible for read-only fast path | Unset (all require full Trust) |
| `NOD_WORKSPACE_EXTRA_PATH` | Optional prefix prepended to restricted workspace `PATH` | Unset |

## Health, logs, and verification

- **Console shell and health:** `curl -fsS http://127.0.0.1:5845/api/health` (expected `200`).
- **Auth boundary smoke check:** `curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:5845/api/status` (expected `401` without PIN session on gated deployments, or check console auth contract).
- **Logs:** All services emit structured diagnostics to `stderr` / `journald` (never logging tokens, PINs, or cookies).
- **Offline self-checks:**
  - `python3 -m py_compile $(find cavalier -name '*.py' | sort)` (exit `0`)
  - `PYTHONPATH=. python3 -m unittest discover -s cavalier/tests -v` (exit `0`, zero Playwright dependency)
  - `node --check` on every non-vendor `.js` file under `cavalier/ui/` (exit `0`)
  - `pnpm run check` for Nod TypeScript lint, typecheck, and architecture checks (exit `0`)

## Failure modes and guardrails

| Failure mode | System behavior | Operator recovery |
| --- | --- | --- |
| Configured HALT DB/file missing, corrupt, or set to `1` | Fail closed: Nod skips scheduled work, Console returns `423 Locked` on mutations | Fix DB/file readability or explicitly clear HALT after investigation |
| X challenge, login wall, or media/length rejection mid-thread | Immediate stop, circuit breaker trips on challenge/login, returns structured receipt with `shipped_urls` and `failed_at_index`, zero rewording | Resolve challenge or edit copy manually, re-approve, and resume strictly from `failed_at_index` |
| External metrics endpoint rate-limits or times out | Records `"unavailable"` honestly; skips delta comparison and suppresses false drop alerts | Retry snapshot later once rate limit clears |
| Untrusted MCP server advertises read-like tool or empty `action` | Fast path denied in `src/server/trust.ts`; routed to full Trust evaluation | Only add verified loopback services to `NOD_TRUSTED_LOOPBACK_MCP_SERVICES` |
| Symlink escapes workspace or media root | Blocked by `realpathSync` / `O_NOFOLLOW` regular-file verification | Keep workspace and media files strictly inside allowed base directories |
| Optional `playwright` package not installed | Core console, bridge, preflight, metrics, and unit tests run cleanly | Install `pip install -e ".[browser]"` only if browser automation is required |
