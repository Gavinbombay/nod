---
name: social-voice-and-claims-gate
description: "Use when drafting, rewriting, or pre-flight checking public social posts, replies, threads, or articles for authentic human voice, privacy/persona leak safety, and verified factual receipts before operator approval."
---

# Social Voice and Claims Gate

Draft or rewrite public posts, replies, threads, and articles in a configured human voice, run a mechanical privacy and persona leak check, and verify every factual claim against saved receipts before presenting exact text for operator approval.

## Scope Boundary

- **Owns:** Pre-publish drafting, voice rewriting, privacy/persona leak sweeps, banned-term checks, and factual receipt verification for public social copy.
- **Out of scope:** Autonomous publishing without explicit operator approval, post-publish analytics (use `quiet-metrics-logger`), and live infrastructure checks (use `verify-before-reporting`).

## Guardrails

- **Drafting only, never permission to post.** Every outgoing post, reply, thread, or article requires explicit human approval on the exact final text. If a single word changes, re-show the updated draft and wait for fresh approval.
- **Zero em dashes and zero en dashes.** Use plain ASCII hyphens, colons, commas, or separate sentences.
- **Zero secrets, private paths, or persona leaks.** Verify finished text, links, alt text, and image prompts contain zero API keys, bearer tokens, RFC1918 or loopback IPs, absolute local filesystem paths, unreleased internal codenames, or banned terms from the active persona config (`CAVALIER_PERSONA_FILE`).
- **Zero synthetic AI-disclosure labels.** Omit decorative synthetic AI-disclosure badges, corner tags, and footers. Strip EXIF and C2PA metadata from exported media before upload.
- **Never cite unreleased work or invented metrics.** Confirm every cited version, benchmark, tag, or repo is public and backed by a recorded receipt.

## 1. Apply Voice and Register Rules

Load voice settings from the operator's persona file (`handle`, `display_name`, `brand_rules`, `receipts`) and apply two distinct registers:

- **Quick replies:** Short, direct, natural contractions, conversational rhythm. React to the other person's specific point first. Trim anything drifting past 280 characters unless it genuinely needs a short technical breakdown.
- **Original posts and threads:** Proper capitalization, short punchy sentences, plain builder language. Open with a concrete hook or real surprise rather than a dense wall of metrics. Put dense numbers, methodology, and caveats in follow-up posts.
- **First-person ownership:** Prefer `I` and `my` for first-hand work. Never write corporate `we` unless quoting an actual multi-person team.
- **Honesty beside every win:** Pair every positive result with its real limit, caveat, or miss. Spell out obscure acronyms once in plain English.
- **Credit featured work:** Name or `@handle` the authors of tools, forks, or benchmarks referenced in the draft.

## 2. Mechanical Pre-Flight Sweep (Four Gates)

Check every line before presenting a draft for approval:

1. **Punctuation and format gate:** Zero typographic dashes (U+2014 or U+2013), clean platform character limits, max 1 `16:9` image per X post (or `1500x600` `5:2` for X Articles), and bug/regression artwork restricted strictly to bug, failure, regression, or satire posts.
2. **Privacy and leak gate:** Scan body copy, URLs, and image prompts against `banned_terms`, secret/token regexes, private/loopback IP ranges, and local filesystem paths.
3. **Claims and receipts gate:** Extract numeric claims (`%`, `x`, `ms`, `GB`, `MiB`, `tok/s`, `W`, `vX.Y.Z`) and match each against verified entries in `persona.receipts` or live source artifacts. Flag unbacked figures as `claim_needs_receipt` and remove or soften them rather than guessing.
4. **Link and attribution gate:** Verify every URL is a clean `https:` destination pointing directly to the cited resource, and respect per-thread link caps (1 link per reply, max 2 to 3 link drops per debate).

## 3. Present Cleanly for Approval

- Present the exact quoted draft text, target URL (for replies), any attached media path and aspect ratio, and a compact summary of pre-flight warnings or dropped claims.
- When reviewing multiple drafts, present them one by one unless the operator explicitly requests a batch.
- Edit discipline: when asked to add or tweak a single line, modify only that line. Never swap a linked post or rewrite untouched lines.
