---
name: x-thread-and-reply-chain
description: "Use when publishing an approved multi-post X thread as a sequential verified reply chain: one post at a time, atomic paste, wait for media readiness, verify each live URL before chaining the next, and stop cleanly without rewording on any rejection."
---

# X Thread and Reply-Chain Publisher

Publish an explicitly approved multi-post X thread reliably by chaining verified single replies one hop at a time, avoiding X's multi-box composer failures, typing corruption, media timeouts, and partial-thread duplication.

## Scope Boundary

- **Owns:** Exact-text mechanical execution of an operator-approved post or thread as a sequential verified reply chain, plus structured failure receipts.
- **Out of scope:** Drafting or editing copy (use `social-voice-and-claims-gate`), inventing rewrites on length/media errors, or posting without prior exact-text approval.

## Guardrails

- **Never use X's multi-box `+` / `Post all` composer.** Multi-box threads can drop attachments, reorder posts, or silently corrupt long copy mid-submit.
- **Exact text only, never reword.** If a hop hits a character-limit rejection, media rejection, challenge, or login wall, stop immediately and return the exact failure receipt. Never trim, paraphrase, or retry blindly.
- **Respect HALT and circuit breakers.** Refuse to run if the system HALT gate is active or the browser driver circuit breaker is tripped.
- **Verify every hop live before chaining.** Never send hop `k+1` until hop `k` has a confirmed `https://x.com/<handle>/status/<id>` URL.
- **Prevent double-posting.** Record each shipped URL immediately after confirmation. If a resume is requested after a failure at index `k`, start strictly from index `k` using hop `k-1`'s verified URL.

## Sequential Reply-Chain Procedure

1. **Pre-flight verify:** Confirm operator approval on the exact ordered array of posts, verify `handle` matches the active session, verify every media attachment passes regular-file containment and aspect checks (`16:9`, max 1 image per post unless explicitly configured), and run `social-voice-and-claims-gate`.
2. **Hop 1 (Root post):**
   - Open the clean composer for the root post.
   - Insert the exact approved text **atomically** (clipboard paste or `insert_text`), never character-by-character typing (which mangles Unicode, URLs, and line breaks).
   - Attach media if specified and wait until the upload reports ready and the submit button is enabled (up to 90s timeout for `.mp4` video processing).
   - Submit, then capture and validate the live status URL (`https://x.com/<handle>/status/<id>`).
   - Persist the receipt (`index: 0`, `url`, `timestamp`) before continuing.
3. **Hops 2..N (Verified replies):**
   - Pause with a non-uniform human-paced delta between hops (anti-periodic scheduler / Shaker window).
   - Navigate directly to the verified live URL of hop `k-1`.
   - Open the reply composer on that status page.
   - Insert exact text atomically, attach media if present, poll until upload shows ready and submit is enabled (up to 90s).
   - Submit, capture, and verify the live reply URL (`https://x.com/<handle>/status/<id>`).
   - Persist receipt for hop `k` before proceeding.
4. **Stop-on-failure receipt:**
   - On challenge/CAPTCHA, login redirect, rate limit, length rejection, or media failure, halt immediately (tripping the circuit breaker on challenges or login walls).
   - Return structured JSON containing:
     - `ok`: `false`
     - `shipped_urls`: ordered list of confirmed live URLs already posted
     - `failed_at_index`: 0-based index that failed
     - `reason`: concise category (`challenge`, `login_wall`, `length_rejected`, `media_rejected`, `media_timeout`, `url_unverified`)
     - `error`: safe diagnostic string (zero tokens or cookies)

## Post-Chain Verification

- Spot-check the root URL to confirm the thread renders in intended order with intact text and loaded media.
- Log each confirmed live URL in the local archive / social database so duplicate checks block accidental reposting.
