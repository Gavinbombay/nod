# Security Policy

## Supported Versions

| Version | Supported |
| --- | --- |
| `1.0.0-cavalier` | Yes |
| Earlier forks / snapshots | No |

## Trust Boundaries and Operator Defaults

This project is designed for **self-hosted loopback operation** behind a TLS-terminating reverse proxy. Do not expose raw application ports directly to the public internet or untrusted LAN segments.

Key default protections:

- **Loopback binding:** The Nod runtime, Cavalier console, and MCP bridge bind to `127.0.0.1` by default.
- **Authentication:** Console mutation and data routes require PIN session auth (with IP-aware lockout rate limiting using `X-Real-IP` / last hop). Bridge and MCP HTTP routes require timing-safe bearer tokens loaded from `0600` files.
- **Fail-closed HALT gate:** Setting `CAVALIER_HALT_DB_PATH` or `CAVALIER_HALT_FILE` causes both Cavalier mutation routes (`HTTP 423`) and Nod scheduled runs to fail closed if halted, unreadable, or corrupt.
- **Fail-closed MCP Trust:** Read-only fast-path classification in `src/server/trust.ts` requires explicit `NOD_TRUSTED_LOOPBACK_MCP_SERVICES` opt-in and a verified read-only `input.action` on multi-action facade tools. Missing or empty actions always go through full Trust evaluation.
- **Filesystem & CLI containment:** Workspace access uses `realpathSync` containment with regular-file checks and a strict environment allowlist. Media and body uploads in `cavalier/bridge/` use `O_NOFOLLOW | O_NONBLOCK` regular-file checks and `--body=` CLI argument guards.
- **Browser & XSS safety:** Frontend modules escape untrusted strings via `esc()`, permit only `https:` links on external surfaces, enforce `Content-Security-Policy` scoped to `'self'`, and exclude `/api/*` from the service worker cache.
- **Persona & skill isolation:** Store private skills outside git (`NOD_EXTRA_SKILLS_DIRS`) and personal persona JSON (`CAVALIER_PERSONA_FILE`) at mode `0600`. Never commit real tokens, cookies, API keys, or private logs.

## Reporting a Vulnerability

Please report suspected vulnerabilities privately via **GitHub Security Advisories** on this repository rather than opening a public issue:

`https://github.com/Gavinbombay/nod/security/advisories/new`

Include a clear reproduction, affected file/endpoint, and impact assessment. Never include live credentials, session cookies, or private personal data in a report.
