---
name: oss-stewardship-and-repo-design
description: "Use when triaging open-source GitHub issues and pull requests through an approval-gated queue, maintaining paced contributor communication, or auditing public repositories against the 10-point repo design rubric."
---

# OSS Stewardship and Repo Design

Operate public open-source repositories safely with approval-gated issue and PR triage, paced communication queues, strict git commit hygiene, and a repeatable 10-point repository design standard.

## Scope Boundary

- **Owns:** Read-only repository audits, drafting approval-gated issue/PR replies, pacing outbound queue items, enforcing README/doc/CI structure, and pre-push hygiene checks.
- **Out of scope:** Unapproved live pushes, auto-closing issues, auto-merging pull requests, or creating public releases without explicit operator approval.

## Guardrails

- **Human approval gate on every public comment or write.** Stage drafted issue replies, PR reviews, and release notes into the approval queue first. Never submit comments, merge PRs, push commits, or flip repo visibility directly from an autonomous turn.
- **Safe CLI invocation.** Pass user-authored bodies via `--body=` (or temp files opened with `O_NOFOLLOW`) so text starting with `-` can never trigger CLI flag injection.
- **Verified commit identity only.** Never commit with placeholder emails (`example.com`, `owner@example.com`, or empty emails). Always use the maintainer's verified GitHub noreply email.
- **Preserve curated public READMEs.** When syncing from an internal working tree to a public mirror, never overwrite a curated public showcase `README.md` or commit internal run logs, scratch files, or local-only skill directories.
- **Pre-push hygiene scan.** Before any push, run a clean archive scan verifying zero secrets, zero API keys, zero private LAN IPs, zero personal filesystem paths, zero em dashes, and zero en dashes.

## 1. Approval-Gated Issue and PR Triage

1. Pull open issues and PRs with bounded read-only calls (`list_issues`, `get_issue`).
2. Read the entire thread, reproduction steps, and related code before drafting.
3. Draft concise, plain-English replies that answer the technical question directly, acknowledge bugs honestly, and link only public files or commits.
4. Enqueue drafts into the approval drawer with full source context. Respect pacing limits so multiple outbound comments never burst out simultaneously.
5. After operator approval, execute the queued action, verify the returned live URL receipt, and record it in the audit log.

## 2. 10-Point Public Repo Design Bar

Audit every public repository against these 10 checks:

| # | Check | Pass Criteria |
| --- | --- | --- |
| 1 | Clean root and `docs/` | 10 to 16 root entries; zero run logs, scratch dumps, or private files. |
| 2 | `README.md` blueprint | Centered 88px mark, title, 3 to 6 word tagline, 3 local SVG badges, 16:9 zero-text hero, bold summary, nav bar, `For AI agents`. |
| 3 | Operator and design docs | `HOW-IT-WORKS.md` and `DESIGN.md` accurate, readable, and honest about capability limits. |
| 4 | Security audit and policy | `AUDIT.md` matches the audited commit SHA; `docs/SECURITY.md` documents loopback and trust boundaries. |
| 5 | License and provenance | `LICENSE` and `NOTICE` present (crediting upstream and third-party libraries); screenshots documented in `docs/CAPTURES.md`. |
| 6 | Offline-safe CI | `.github/workflows/ci.yml` passes on `ubuntu-latest` with `permissions: { contents: read }`, concurrency cancel, and zero secret/GPU deps. |
| 7 | SemVer release | Tags and GitHub Releases (`vX.Y.Z`) match the package manifest version with clean notes. |
| 8 | Repo metadata | About description, topics, `docs/REPO-METADATA.md`, and `1280x640` `docs/social-preview.png` (EXIF stripped). |
| 9 | Hygiene and prose gate | Zero secret/PII/path hits, zero em/en dashes, zero external hosted badge trackers. |
| 10 | Commit and mirror discipline | Verified noreply commit identity; curated showcase `README.md` preserved on sync. |

## 3. Badge and Asset Standards

- Host all README badges locally under `docs/badges/` as crisp SVGs (`license.svg`, `build.svg`, `security-audit.svg`).
- Keep hero banners `16:9` with zero embedded text, letters, or watermarks.
- Document every screenshot in `docs/CAPTURES.md` using synthetic demo data (zero private accounts or personal data).
