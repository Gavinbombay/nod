# How Cavalier Works

A plain-English operator guide covering the mental model, module map, runtime paths, request lifecycle, health checks, logs, and failure modes.

## Mental model

Three cooperating loopback services sit behind one TLS reverse proxy:

1. **Cavalier Console (`cavalier/console`, default `:5845`):** Serves the 5-bay Optical Holo v64 smoked-glass cockpit (`1 Chat | 2 Social | 3 Projects | 4 Fleet | 5 Deck`, Cavalier v1.2), including 3D Holo Radar WoL node controls, the CLI Agent Mission Runner, `/wake` and `/cli` slash commands, the Agent Capabilities Row, and GitHub Automations & Living Dossiers, manages operator PIN sessions, enforces HALT (`HTTP 423`), runs the 10-check preflight engine, stores SQLite state (`cavalier.db`), and logs quiet daily metrics snapshots.
2. **Hardened Nod Runtime (`src/server`, default `:5840`):** Provides the AI agent loop, model routing, tool trust evaluation, schedule gating, sandboxed local workspace tools, and skill discovery (`skills/` plus optional read-only `NOD_EXTRA_SKILLS_DIRS`).
3. **Cavalier Bridge / MCP (`cavalier/bridge`, default `:5843`):** Exposes **8 compact `cavalier_*` MCP facade tools** (`cavalier_social`, `cavalier_hud`, `cavalier_code`, `cavalier_fleet`, `cavalier_hunts`, `cavalier_focus`, `cavalier_arena`, `cavalier_automations`) plus **52+ legacy MCP tools** (`token_split=true`), optional lazy Playwright reply-chain publishing (`/api/x/publish-reply-chain`), and safe GitHub/HF staging.

Across `cavalier/core`, `cavalier/console`, and `cavalier/bridge`, the Python runtime spans **20,900+ lines** of pure Python 3.12+ stdlib code (zero stubs, optional `playwright` extra). All personal handles, repeat-target rosters, skip lists, banned leak terms, verified benchmark receipts, metrics milestones, and environment secrets load dynamically from externalized `runtime.env` and `CAVALIER_PERSONA_FILE` JSON. None of that data lives in git.

## Module map

| Path | Role |
| --- | --- |
| `src/server/trust.ts` | Fail-closed MCP read classification requiring `NOD_TRUSTED_LOOPBACK_MCP_SERVICES` and verified read-only `input.action` |
| `src/server/schedules.ts` | Fail-closed HALT gate reading `CAVALIER_HALT_DB_PATH` or `CAVALIER_HALT_FILE` |
| `src/providers/local-workspace.ts` | Workspace sandboxing with `realpathSync` containment and strict env allowlist |
| `scripts/start-cavalier.sh` | Env-driven launcher for the hardened Nod runtime (reads `CAVALIER_ENV_FILE`) |
| `scripts/stdio-mcp-http-bridge.mjs` | Stdio-to-HTTP MCP bridge with `crypto.timingSafeEqual` bearer auth |
| `cavalier/core/config.py` | `CavalierConfig.from_env()` and safe `load_persona()` loader |
| `cavalier/core/router.py` | Declarative `HttpRouter` with HTTP/1.1 body draining, GET/HEAD/OPTIONS body rejection, CSP/security headers, and JSON errors |
| `cavalier/core/http_pool.py` | Bounded `LoopbackClient` (redirect-safe) and `parallel_fetch()` thread pool |
| `cavalier/core/halt.py` | Shared SQLite/flag fail-closed HALT manager |
| `cavalier/core/shaker.py` | Anti-periodic active-hour scheduler with capped After-Hours Override, HALT check, and `0600` JSONL audit log |
| `cavalier/core/preflight.py` | 10-check voice, leak, AI-slop, claims-receipt, X `16:9`, bug-art, and X Article `5:2` (`1500x600`) + `#` heading engine |
| `cavalier/core/metrics.py` | Quiet Daily Metrics Logger with `"unavailable"` honesty and milestone-only alerts |
| `cavalier/bridge/chrome_driver.py` | Lazy-loaded Playwright driver with sequential verified 1-by-1 reply-chain publishing |
| `cavalier/bridge/github_tools.py`, `hf_tools.py`, `ops_tools.py` | Approval-gated staging using `O_NOFOLLOW | O_NONBLOCK`, `--body=` flag guards, and safe archive extraction |
| `cavalier/console/` | Web console server, idempotent SQLite migrations, terminal-state guards, LAYA safety gate, and UI static serving |
| `cavalier/ui/` | 5-bay Optical Holo v64 ES modules (`?v=64`), unified `css/tokens.css`, 4 themes, `sw.js` (`cavalier-mfd-v64` pending stamp), 3D Spatial Fleet Radar (sleeping WoL nodes + Node Action Card) & Memory stages, CLI Agent Mission Runner (`js/cli-agents-panel.js`), `/wake` & `/cli` slash commands, Swipe Deck, Visual Thread Rail, A/B Diff Comparator, Media Lightbox, Command Palette, and mobile thumb dock |
| `skills/` | 11 generic, hardware-agnostic, PII-free public skills (adds `fleet-wol-and-cli-dispatch` alongside `task-challenge-and-dossier` and `github-heartbeat-stewardship`) |

## Request lifecycle

1. **Browser -> Console (`:5845`):** Request hits `HttpRouter`. Public shell/health routes return immediately. Protected `/api/*` routes verify the PIN session cookie and check HALT state for mutations. Rejected `401`/`413`/`423` requests drain the HTTP/1.1 body cleanly before responding so reverse-proxy keep-alive connections never desync; `Transfer-Encoding` + `Content-Length` smuggling attempts return `400`.
2. **Draft & Preflight:** When the operator edits a post, reply, thread, or X Article (`1500x600` `5:2` cover + `#` single-H1 mobile indicator) in **2 Social** or Studio, `/api/preflight` runs all 10 checks against the loaded persona rules and receipts and returns expandable PASS/WARN/FAIL LED rows.
3. **Human Approval & Publishing:** Saving a draft, triaging in the Tinder Swipe Deck, reordering in the Visual Thread Rail, or clicking **Queue in Shaker** persists locally. Locked/terminal items refuse silent mutation (`409 item_locked`). Nothing goes live until the operator explicitly approves exact text. Multi-post threads execute via `/api/x/publish-reply-chain` hop by hop: root post URL verified -> hop 2 reply on root URL verified -> hop `k` reply on hop `k-1` verified, pausing non-uniformly between hops.
4. **Metrics Collection:** `POST /api/social/metrics/snapshot` triggers read-only collectors, writes timestamped rows to `metrics_snapshots`, computes deltas from the last confirmed numeric snapshot, marks errors as `"unavailable"`, and emits milestone alerts only when configured thresholds cross.
5. **Wake-on-LAN & CLI Dispatch (v1.2):** `GET /api/fleet/power` merges sleeping WoL rigs onto the 3D Holo Radar (`MAC` and LAN IPs scrubbed). Operator-authenticated `POST /api/fleet/power/{wake,wake-for-job,lease,unpin,sleep}` logs reasons, enforces time-boxed leases, and allows graceful non-forced sleep only (zero cold-shutdown). `POST /api/cli-agents/dispatch` runs catalog-registered binaries with `shell=False` under strict workspace containment in `Read-Only Deep Dive` (optionally linked to a Living Dossier `case_id`) or ephemeral `Isolated Worktree Patch` mode, redacts secrets, caps output, exposes sanitized logs and bounded `git diff` receipts via `GET /api/cli-agents/runs/<id>`, and supports `POST /api/cli-agents/runs/<id>/cancel` (all mutations PIN-only and HALT `423`).

## Runtime paths and environment variables

| Variable | Purpose | Default |
| --- | --- | --- |
| `CAVALIER_ENV_FILE` | Path to `0600` externalized `runtime.env` | Unset (uses process env) |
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
- **Service worker check:** `/sw.js` serves the active versioned cache (`cavalier-mfd-v64` update pending verification) with `cache-control: no-cache`, bypassing `/api/*` and `/ws`.
- **Auth boundary smoke check:** `curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:5845/api/status` (expected `401` without PIN session on gated deployments).
- **Logs:** All services emit structured diagnostics to `stderr` / `journald` (never logging tokens, PINs, or cookies).
- **Offline self-checks (v64 counts pending verifier stamp; prior v63b baseline was 287 passing: 265 Python + 22 Nod TS):**
  - `python3 -m py_compile $(find cavalier -name '*.py' | sort)` (exit `0`)
  - `PYTHONPATH=. python3 -m unittest discover -s cavalier/tests -v` (`211/211` OK, zero Playwright dependency)
  - `find cavalier/ui -name '*.js' ! -path '*/vendor/*' | xargs -n1 node --check` (exit `0`, all `?v=58`)
  - `pnpm run check` and `tsx --test tests/cavalier-hardening.test.ts tests/trust-jev.test.ts` (`22/22` pass)

## Failure modes and guardrails

| Failure mode | System behavior | Operator recovery |
| --- | --- | --- |
| Configured HALT DB/file missing, corrupt, or set to `1` | Fail closed: Nod skips scheduled work, Console/Bridge return `423 Locked` on mutations | Fix DB/file readability or explicitly clear HALT after investigation |
| Bridge edits locked/queued/terminal social item | Rejected with `409 item_locked` (and `403 thread_membership_mismatch` on cross-thread reorder) | Create a fresh draft or unlock intentionally in Console |
| X challenge, login wall, or media/length rejection mid-thread | Immediate stop, circuit breaker trips on challenge/login, returns structured receipt with `shipped_urls` and `failed_at_index`, zero rewording | Resolve challenge or edit copy manually, re-approve, and resume strictly from `failed_at_index` |
| External metrics endpoint rate-limits or times out | Records `"unavailable"` honestly; skips delta comparison and suppresses false drop alerts | Retry snapshot later once rate limit clears |
| Untrusted MCP server advertises read-like tool or empty `action` | Fast path denied in `src/server/trust.ts`; routed to full Trust evaluation | Only add verified loopback services to `NOD_TRUSTED_LOOPBACK_MCP_SERVICES` |
| Symlink escapes workspace or media root | Blocked by `realpathSync` / `O_NOFOLLOW` regular-file verification | Keep workspace and media files strictly inside allowed base directories |
| Optional `playwright` package not installed | Core console, bridge, preflight, metrics, and unit tests run cleanly | Install `pip install -e ".[browser]"` only if browser automation is required |
