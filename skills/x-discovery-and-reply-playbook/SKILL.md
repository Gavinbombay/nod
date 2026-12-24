---
name: x-discovery-and-reply-playbook
description: "Use when scouting X threads, maintaining a curated repeat-target roster, filtering skip lists, capping link drops per debate, and staging substance-first delta replies for human approval."
---

# X Discovery and Reply Playbook

Scout relevant builder conversations at a human pace, maintain a curated repeat-target roster, filter noise and duplicate authors cleanly, and draft concise substance-first replies that earn trust without spamming.

## Scope Boundary

- **Owns:** Read-only discovery, target filtering, repeat-target roster cadence, link-drop cap enforcement, duplicate-author checks, and staging draft replies for human approval.
- **Out of scope:** Auto-posting, auto-liking, auto-following, mass DMing, and engagement farming.

## Guardrails

- **Human approval gate on every reply.** Discovery stages candidate drafts into the review queue only. Never publish, like, or follow automatically.
- **Read persona config dynamically.** Load `repeat_targets`, `skip_authors`, `link_drop_cap`, and `receipts` from the active persona file (`CAVALIER_PERSONA_FILE`) rather than hardcoding personal handles inside shared skills.
- **Human-paced cadence.** Operate inside configured active-hour windows with jittered, non-uniform intervals between checks. Respect burst governors and halt immediately on HALT or rate-limit signals.
- **Never argue for sport.** Skip bait threads, "well actually" corrections, hype-only launches, content farms, crypto shills, political fights, and unverified claim wars.

## 1. Curated Repeat-Target Roster

- Maintain a short roster of bigger, respected builders in your exact technical domain (`persona.repeat_targets`).
- Return to roster accounts when you have **one specific thing to add**: a real measured detail from your own setup, a sharp technical question, or a genuinely relevant observation.
- Never spam consecutive posts by the same account, never reply to the same thread repeatedly unless continuing an active back-and-forth, and never drop consecutive link-only replies.

## 2. Target Qualification Filters

Accept a candidate thread only when it meets these criteria:

- **Freshness:** Recent enough that a thoughtful reply still joins the live conversation.
- **Topic fit:** Overlaps directly with hands-on work where you have verified receipts or genuine lived experience.
- **Deduplication:** Author is not on the temporary `skip_authors` cooldown list (from recent cold replies), and the exact status ID has not already been drafted, held, passed, or replied to.
- **Signal over size:** Real practitioners sharing numbers, trade-offs, or build questions beat tiny engagement-bait accounts or repost bots.

## 3. Substance-Over-Praise Delta Replies

Every staged reply should deliver a clear delta:

1. **React to their exact point first.** Skip `"Great post!"` or `"Agree 100%"` openers.
2. **Add one concrete detail or honest question.** Share a measured result (reporting the miss beside the win) or ask a targeted engineering question they can actually answer.
3. **Put your own project/link last, or leave it out.** If a link genuinely adds proof, put one clean URL on its own final line. Never attach two competing links to one reply.
4. **Enforce link-drop caps.** Track debate topics and hold drafts once you hit `link_drop_cap` (default 2 to 3 link drops per active debate). Mark held drafts as `held` (good copy saved for another day), distinct from `passed` (off-topic or bad fit).

## 4. Logging Outcomes

Record every reviewed target in the local DB or CSV log with:
- timestamp (local timezone), author handle, target status URL, linked post URL (if any)
- status: `posted`, `held`, `passed`, or `draft`
- confirmed live reply URL when shipped
- short note explaining why a draft was held or passed (never copy private info into notes)
