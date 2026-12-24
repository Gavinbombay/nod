# Security Audit Record

| Field | Value |
| --- | --- |
| Status | `CLEAN_PASS` |
| Audited Runtime Commit | `6e89bd4ba5b4cf2feebf041a724c41ac9f50ec1f` (`6e89bd4b`) |
| Fork Delta Base | `47407008` (upstream `n8n-io/nod`) |
| Initial Integrated Commit | `8256f00cb83c3adf983178ff64be3134c171714b` (`8256f00c`) |
| Remediation Commit | `fa308f9411c2fff72cb1b6207d1a2cd2d7b7cb0f` (`fa308f94`) |
| Methodology | Two-stage Cloudflare Security Audit Skill review: local Muse Glimmer 1.5 30B 6-wave + fresh adversarial validation prepass, followed by independent high-reasoning Codex Luna (`gpt-6-luna`, `reasoning effort: high`) slice review, remediation sign-off, and closure verification |
| Scope | Fork delta (`47407008..6e89bd4b`): Nod TypeScript hardening, `scripts/`, `cavalier/` Python core/bridge/console, `cavalier/ui/` frontend & service worker, `skills/`, and `.github/workflows/ci.yml` |
| Open Confirmed Findings | `0` Critical, `0` High, `0` Medium, `0` Low, `0` Informational |
| Open Needs Validation | `0` |
| Offline Automated Tests | `219` passing (`197` Python `unittest`, `22` Nod TypeScript hardening & trust tests) + stdio MCP HTTP bridge envelope smoke test (`19` invalid cases rejected) |
| Schema Validators | `validate-findings.cjs`: PASS (`0` open findings); `validate-coverage-ledger.cjs`: PASS across all slice ledgers and final closure ledger |

## Remediated Findings (`SEC-01..SEC-09`)

All 9 source-verified findings identified across the initial prepass (`8256f00c`) and direct review were remediated in `fa308f94` and `6e89bd4b`, covered by targeted regression tests, verified live on loopback/HTTPS, and cleared by final Codex Luna closure review.

| ID | Severity | Component | Summary | Closure |
| --- | --- | --- | --- | --- |
| `SEC-01` | High | `cavalier/core/router.py` | Reject non-empty `Transfer-Encoding`, duplicate or comma-separated `Content-Length`, and short-read framing with HTTP `400` and `should_close=True`; skip JSON parsing for `image/` and `video/` uploads. | Fixed in `fa308f94`; live TE+CL verified `400`. |
| `SEC-02` | High | `cavalier/console/routes/social.py`, `cavalier/console/db.py` | Restrict `POST /api/social/bulk-archive` and `bulk_archive_social()` strictly to `status="ARCHIVED"`; split scout pass-stale to kind-scoped `pass_scout_items()`. | Fixed in `fa308f94`; verified clean. |
| `SEC-03` | High | `cavalier/console/routes/social.py`, `cavalier/console/db.py` | Strip privileged fields (`proof_preflight`, `laya_verdict`, `approval_receipt`, `final_text`, `shipped_at_utc`, `live_url`) and clamp non-PIN statuses on `/new` and `/ingest`; require passing preflight before PIN callers queue posts. | Fixed in `fa308f94`; verified clean. |
| `SEC-04` | Medium | `cavalier/console/routes/comms.py`, `cavalier/console/db.py` | Restrict non-PIN `POST /api/comms/ingest` to `PENDING`/`WAITING_OPERATOR`, drop `approval_receipt`, and prevent `ON CONFLICT` from overwriting terminal `APPROVED`/`DISMISSED`/`ARCHIVED` rows. | Fixed in `fa308f94`; verified clean. |
| `SEC-05` | Medium | `cavalier/bridge/server.py`, `cavalier/bridge/github_tools.py` | Gate `handoff_import_media` on `auth_scope == "operator"`, validate `target_name` suffix against `ALLOWED_IMAGE_EXTS`, and write via `os.fdopen(fd, "wb")` on the `O_NOFOLLOW` descriptor. | Fixed in `fa308f94`; verified clean. |
| `SEC-06` | Medium | `cavalier/bridge/server.py` | Strictly validate `item_id` (`^[A-Za-z0-9_-]{1,128}$`) and `gid` (`^[0-9]{1,18}$`) before interpolating into internal `_mfd_post` loopback URLs. | Fixed in `fa308f94`; verified clean. |
| `SEC-07` | Medium | `cavalier/console/routes/social.py`, `cavalier/console/server.py` | Enforce explicit safe media extension allowlist (`.png`, `.jpg`, `.jpeg`, `.webp`, `.gif`, `.mp4`, `.mov`, `.webm`) on upload; emit `Content-Disposition: attachment` for non-image/non-video MIME types (including `image/svg+xml`). | Fixed in `fa308f94`; verified clean. |
| `SEC-08` | Low | `cavalier/bridge/server.py` | Ignore caller-supplied `override_data` in `metrics_snapshot` unless `auth_scope == "operator"`; enforce Shaker `can_start_publish(...)` on live `POST /api/x/publish-reply`. | Fixed in `fa308f94`; verified clean. |
| `SEC-09` | Low | `scripts/stdio-mcp-http-bridge.mjs` | Validate single and batch JSON-RPC 2.0 envelopes (`jsonrpc === "2.0"`, plain object, valid `method`, object/array `params`, reject reserved `__bridge_init__` ID) before child stdin receives bytes (`400 -32600`); suppress raw internal error messages on `500`. | Fixed in `fa308f94` & `6e89bd4b`; `final-signoff-r2` `CLEAN_PASS`. |

## Verified Trust Boundaries & Coverage

1. **Nod Core (`src/`, `scripts/`)**:
   - `src/server/trust.ts`: owner-scoped `discovered_connections` lookup, explicit `NOD_TRUSTED_LOOPBACK_MCP_SERVICES` opt-in, loopback endpoint validation, and fail-closed facade action allowlist.
   - `src/server/schedules.ts`: fail-closed `isCavalierHalted()` when `CAVALIER_HALT_FILE` or `CAVALIER_HALT_DB_PATH` is configured and halted, missing, corrupt, or unreadable.
   - `src/providers/local-workspace.ts`: `realpathSync` containment on read/write, `lstat` + `O_NOFOLLOW` + `O_NONBLOCK` bounded reads, and strict allowlisted subprocess environment.
   - `src/providers/pi/skills.ts`: read-only `NOD_EXTRA_SKILLS_DIRS` loading with symlink escape rejection and built-in ID override protection.
   - `scripts/stdio-mcp-http-bridge.mjs`: loopback-only bind, SHA-256 + `timingSafeEqual` bearer authentication, child env secret stripping, 2 MiB body cap, and strict JSON-RPC 2.0 envelope validation.
2. **Cavalier Python Core & Bridge (`cavalier/core/`, `cavalier/bridge/`)**:
   - `router.py` (`14/14` coverage units): strict framing & keep-alive body draining, PBKDF2 PIN gate with lockout, CSP/security headers, and fail-closed HALT `423` checks.
   - `http_pool.py`: loopback-only validation, 3xx redirect blocking, timeout and response size caps.
   - `shaker.py` & `halt.py`: fail-closed HALT enforcement, time-boxed MCP override cap (`120m`), and `0600` `O_NOFOLLOW` audit-before-mutate JSONL logging.
   - `chrome_driver.py`, `github_tools.py`, `hf_tools.py`: lazy Playwright loading, strict URL and media path validation, `O_NOFOLLOW | O_NONBLOCK` regular-file containment, and `--body=` plus `--` CLI flag-injection guards.
3. **Cavalier Console & Routes (`cavalier/console/`)**:
   - `25/25` coverage units verified across route auth levels (`public`, `pin`, `pin_or_bridge`) and HALT `423` mutation guards, parameterized SQL, safe migrations, media/static containment, and bounded HTTP `Range` chunk streaming.
4. **Workbench Frontend (`cavalier/ui/`)**:
   - `24/24` coverage units (`CLEAN_PASS`): consistent `esc()` HTML escaping, `safeUrl()` `https:` host allowlisting, zero `eval`/`document.write`/inline handlers, `sw.js` strict `/api/*` bypass, and opt-in lazy 3D loading.
5. **CI & Supply Chain (`.github/workflows/ci.yml`)**:
   - Least-privilege `permissions: { contents: read }`, concurrency cancellation, upstream release/secret workflows removed, Python 3.12 compile/unit tests, Node 24 syntax check, and style/privacy hygiene gate.

## Operator Deployment Preconditions

These controls are external to application source and must be enforced by the deploying operator:

- **Reverse-Proxy Client IP Headers (`MUSE-W2-02` note)**: `extract_client_ip()` trusts `X-Real-IP` and the final hop of `X-Forwarded-For` only when the peer socket is loopback (`127.0.0.1` or `::1`). Any reverse proxy terminating external traffic on loopback must overwrite `X-Real-IP` (or append the real peer IP to `X-Forwarded-For`) so unauthenticated callers cannot spoof source IP headers to rotate PIN lockout buckets.
- **Loopback-Only Bind & TLS Edge**: Keep Nod, Cavalier Bridge, Cavalier Console, and the stdio MCP HTTP bridge bound strictly to loopback (`127.0.0.1` / `::1`) behind an authenticated TLS reverse proxy.
- **Secret & Data Directory Permissions**: Keep token files, PIN records, persona JSON, private skill overlays, and audit logs restricted to the owning service user (`0600` files, `0700` directories).
- **Trusted Local Harness & Workspace Roots**: The workspace provider (`local-workspace.ts`) executes shell commands in an isolated thread directory and env allowlist; treat local workspace binaries and configured external skill directories as trusted operator-managed roots.
- **Publication Boundary**: Release commits are prepared locally with verified authorship; publishing tags or pushing to a public remote is a manual post-audit owner action.

## Pre-Push Verification

- Runtime SHA audited: `6e89bd4ba5b4cf2feebf041a724c41ac9f50ec1f`
- This file (`AUDIT.md`) and `docs/badges/security-audit.svg` are committed as a docs-only update on top of the audited runtime SHA.
- Hygiene scanner (`crew-scan.py`), mechanical fork-delta grep, commit authorship verification, and Streamline release preflight are executed on the final `git archive HEAD` snapshot prior to handoff.

## Post-Cutover Auth & Mobile UX Patch (`6e89bd4b`)

- Added legacy `salt_hex`/`hash_hex`/`pin_length` schema compatibility to `PinGate` in `cavalier/core/router.py` (preserving PBKDF2-HMAC-SHA256 `dklen=32`, constant-time compare, and lockout behavior), added `Max-Age` cookie persistence and cached `_active_model` status in `cavalier/console/routes/auth.py`, added `touch-action: manipulation` + mobile `16px` input font sizing in `cavalier/ui/css/workbench.css`, added in-flight `unlocking` guard and explicit error mapping in `cavalier/ui/js/app.js`, and bumped `cavalier/ui/sw.js` to `cavalier-workbench-v2`.
- Focused Codex Luna (`gpt-6-luna`, `reasoning effort: high`) diff audit on `90080067..6e89bd4b`: `CLEAN_PASS` (`0` findings). Live HTTPS mobile touch check and authenticated 4-workspace Playwright E2E verified (`0` console/page/HTTP errors, `0px` overflow, `scale=1`).
