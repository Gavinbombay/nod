---
name: verify-before-reporting
description: "Use when checking live hosts, services, GPUs, containers, job queues, deployments, or test runs so every reported fact is verified directly and clearly separated into confirmed versus unverified status."
---

# Verify Before Reporting

Check live hosts, services, endpoints, queues, and test suites directly before reporting status, separating confirmed live observations from unverified items, stale logs, or secondhand notes.

## Scope Boundary

- **Owns:** Read-only direct verification of hosts, services, processes, storage, accelerators, endpoints, queues, and automated checks, plus structured confirmed-versus-unverified reporting.
- **Out of scope:** Restarting, killing, or modifying live workloads without explicit approval, drafting public posts (use `social-voice-and-claims-gate`), and collecting public social metrics (use `quiet-metrics-logger`).

## Guardrails

- **Verify directly, never relay guesses.** Never claim a service is healthy, a job is queued, a backup exists, or tests pass solely from an older log, a config file, or another agent's message. Check the actual live target.
- **Read-only inspection first.** Do not restart services, clear data, kill processes, or alter production state unless explicitly instructed.
- **Never print secrets.** Never dump `.env` files, bearer tokens, API keys, cookies, or credential-bearing configs into reports or logs.
- **Zero fabricated stats.** If a check cannot be run or a host is unreachable, mark it `UNVERIFIED` with the exact error or reason. Never fill in plausible numbers or claim partial checks passed.

## 1. Direct Verification Checklist

Inspect only what the request puts in scope using read-only commands:

- **Services and processes:** Live supervisor status (`systemctl is-active`, process listing) and actual listening loopback ports.
- **HTTP health and auth boundaries:** Probe health endpoints for expected `200`, protected routes for expected `401` when unauthenticated, and mutation routes under HALT for expected `423` when applicable.
- **Storage and backups:** Filesystem usage (`df -h`), exact file permissions (`stat`), checksum verification (`sha256sum`), and row counts on copied DBs rather than assuming writes landed.
- **Accelerators (when present):** Direct device visibility, VRAM free/used, utilization, and thermals from vendor tools.
- **Tests and linters:** Capture the exact command, exit code, and pass/fail counts from the current tree (not an earlier commit).
- **UI and browser checks:** Verify real rendered console/page error counts and viewport overflow measurements rather than assuming CSS looks right.

## 2. Structured Reporting Format

Keep status reports concise and unmistakably clear:

- **Confirmed:** Bullet each fact verified directly in this turn, citing the live command/endpoint and concrete output (exit code, HTTP status, exact count, permission mode).
- **Unverified / Blocked:** List anything not directly observed (unreachable host, missing credential, skipped test) and why.
- **Changed / Remaining Risk:** Flag discrepancies between expected config and live reality, stale artifacts, or open follow-up actions.
