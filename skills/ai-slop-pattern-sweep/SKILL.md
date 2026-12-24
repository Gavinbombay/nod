---
name: ai-slop-pattern-sweep
description: "Use when auditing social drafts, READMEs, articles, or docs for synthetic AI-generated writing templates, filler hype, decorative hashtags, or unsupported copy, and rewriting them into direct human prose."
---

# AI-Slop Pattern Sweep

Detect and strip synthetic, template-sounding language and decorative filler from social drafts, articles, and documentation before human review or release.

## Scope Boundary

- **Owns:** Pattern detection for synthetic writing habits, buzzword sweeps, rhetorical-template cleanup, and plain-English rewrites that preserve verified facts.
- **Out of scope:** Verifying raw benchmark math (use `social-voice-and-claims-gate`), checking live server state (use `verify-before-reporting`), and publishing content.

## Guardrails

- **Non-destructive flagging first.** Highlight the exact matched phrase and suggest a concrete plain-English rewrite. Never silently change a numeric claim, link, or attribution while tightening prose.
- **Preserve author quirks that sound human.** Do not sterilize natural contractions, brief humor, or conversational phrasing into corporate grammar.
- **Zero em dashes and zero en dashes.** Replace any typographic dash encountered during cleanup with a comma, colon, hyphen, or sentence break.

## High-Signal Pattern Checklist

Flag and rewrite any occurrence of these synthetic patterns:

1. **Binary contrast templates:** Phrases like `"not X, it's Y"`, `"it isn't just X, it's Y"`, or `"less about X, more about Y"` repeated as a crutch. Replace with one plain declarative sentence stating what actually happened.
2. **Throat-clearing openers:** `"Let's dive in"`, `"In today's fast-paced landscape"`, `"Here's the thing"`, `"Excited to announce"`, `"Unpopular opinion"` (when the opinion is ordinary). Cut the opener and start with the concrete fact or result.
3. **AI-polish vocabulary:** `delve`, `leverage`, `utilize`, `robust`, `seamless`, `game-changer`, `paradigm shift`, `unlock`, `elevate`, `supercharge`, `streamlined`, `cutting-edge`, `holistic`, `synergy`, `tapestry`, `testament`. Swap for plain verbs (`use`, `build`, `run`, `cut`, `fix`, `measure`).
4. **Tidy rhetorical triads:** Lists of three abstract nouns or adjectives chained solely for cadence (`faster, smarter, and more resilient`). Keep only items backed by a specific measurement or behavior.
5. **Generic praise and filler closers:** `"Great post!"`, `"Huge milestone!"`, `"Love this!"`, `"Let's go!"`, `"Hope this helps!"`, or emoji-only replies. Either add a concrete technical observation or drop the draft.
6. **Decorative hashtags and excessive emoji:** Hashtags tacked onto technical engineering posts or emoji stapled onto product specs. Remove decorative tags; keep at most one natural human emoji when earned.
7. **Repeated catchphrases across a batch:** Reusing the same joke, analogy, or opener across consecutive drafts. Rotate angles or hold the duplicate draft for a later day.

## Rewrite Workflow

1. Scan the draft line by line against the checklist above and the persona's `ai_polish_terms`.
2. For each hit, record the rule triggered, exact phrase, and a concise rewrite using concrete nouns and active verbs.
3. Re-run `social-voice-and-claims-gate` after rewriting to confirm zero regressions in punctuation, privacy terms, or numeric claims.
4. Keep the final copy shorter than the input whenever possible.
