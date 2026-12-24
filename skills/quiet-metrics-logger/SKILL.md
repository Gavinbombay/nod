---
name: quiet-metrics-logger
description: "Use when taking scheduled or on-demand read-only snapshots of public X, GitHub, and Hugging Face metrics, logging deltas with unavailable honesty, and alerting only when configured milestones cross."
---

# Quiet Metrics Logger

Collect read-only snapshots of public audience, repository, and model-hub metrics into local storage (SQLite and optional markdown export), compute exact deltas, and stay silent unless a configured milestone or significant spike crosses.

## Scope Boundary

- **Owns:** Scheduled and on-demand read-only collection of public metrics, delta math, local snapshot persistence, markdown export, and milestone-only alerts.
- **Out of scope:** Drafting or posting content (use `social-voice-and-claims-gate`), checking server/GPU health (use `verify-before-reporting`), and modifying remote accounts or repositories.

## Guardrails

- **Read-only always.** Never post, like, follow, star, watch, or modify any profile, repo, or hub card during a metrics run.
- **Never guess or carry forward stale numbers.** If an endpoint times out, rate-limits, returns 4xx/5xx, or omits a field, record `"unavailable"` explicitly for that metric rather than interpolating, repeating the last value, or substituting `0`.
- **Quiet by default.** Never interrupt the operator for flat or routine daily noise. Emit an alert strictly when a configured threshold in `persona.metrics_milestones` is crossed.
- **No fabricated growth charts.** Exported summaries and logs must distinguish confirmed counts from `"unavailable"` gaps.

## 1. Load Metrics Configuration

Read tracked surfaces and milestone thresholds from the active persona config (`CAVALIER_PERSONA_FILE`):

- **X / social handle:** followers, following, post count, recent/top post impressions (when publicly accessible).
- **GitHub owner and repositories:** followers, per-repo stars, forks, open issues, latest release tag.
- **Hugging Face / model registries:** public downloads, likes, model count.
- **Milestone arrays:** explicit numeric thresholds per surface (for example `github_repo_stars: [10, 25, 50, 100, 250, 500]`).

## 2. Collect, Persist, and Compute Deltas

1. Fetch each configured surface via bounded read-only HTTP requests with strict timeouts and redirect safety.
2. Persist a timestamped row into the local `metrics_snapshots` table (UTC timestamp plus configured display timezone label).
3. Load the most recent prior snapshot that has a valid numeric value for the same metric and compute exact delta (`+N`, `-N`, or `0`). If the prior snapshot was `"unavailable"` or missing, record delta as `"n/a"`.
4. Optionally append a compact dated row to the configured markdown metrics log.

## 3. Milestone-Only Alerting

Compare each confirmed numeric metric against the previous confirmed value:

- **Milestone crossed:** Trigger one short alert naming the exact surface, metric, previous value, new value, crossed threshold, and snapshot timestamp.
- **No milestone crossed:** Complete quietly with zero notification spam.
- **Partial outages:** Record `"unavailable"` cleanly in storage and surface a concise status badge in the dashboard without sounding a false drop alert.
