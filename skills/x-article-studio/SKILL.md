---
name: x-article-studio
description: "Use when writing, formatting, illustrating, previewing, or post-publish checking long-form X Articles, including mobile dark-mode heading hierarchy, 1500x600 (5:2) cover banners, and read-only lock checklists."
---

# X Article Studio

Produce readable, mobile-ready long-form X Articles with strong visual hierarchy, exact `1500x600` (`5:2`) cover imagery, clean pre-publish verification, and a read-only post-publish lock checklist.

## Scope Boundary

- **Owns:** Long-form X Article formatting, mobile dark-mode typography hierarchy, `5:2` cover banner specification, preview QA, and post-publish verification.
- **Out of scope:** Short reply-chain publishing (use `x-thread-and-reply-chain`), routine metrics tracking (use `quiet-metrics-logger`), and autonomous publishing without approval.

## Guardrails

- **Draft and preview only until approved.** Never click Publish without explicit operator confirmation on the exact final text, cover image, and preview screenshot.
- **Zero em dashes and zero en dashes.** Clean all body copy, headings, pull quotes, and alt text.
- **Strip image metadata.** Export final cover images and inline visuals with zero EXIF or C2PA metadata.
- **Run `social-voice-and-claims-gate` and `ai-slop-pattern-sweep` first.** Every benchmark, version tag, and link inside the article must pass receipt and privacy gates before loading into the composer.

## 1. Mobile Dark-Mode Heading Hierarchy

X's mobile reader (especially in dark mode or with OS Bold Text enabled) flattens subtle formatting:

1. **Use top-level Heading (`# `), NOT Subheading (`## `), for major sections.**
   - Typing `## ` creates a smaller subheading that looks nearly identical to body text on mobile and blends into the paragraph beneath it.
   - Reserve `## ` strictly for nested sub-points inside a major section.
2. **Insert clear section breaks.** Use horizontal dividers (`---`) or intentional inline visuals before major shifts in topic so long sections never read as a wall of text.
3. **Bold one anchor sentence per section.** Never bold entire paragraphs. Contrast only guides skimmers when most prose stays regular weight.
4. **Use blockquotes (`> `) sparingly for pull lines.** Highlight one sharp verdict, creed, or key lesson per few sections so it renders with a vertical accent bar on mobile.
5. **Tight structured lists.** Keep bulleted or numbered takeaways to 2 to 4 concise items starting with a bold lead-in phrase, then return to clean prose.
6. **Visual pacing.** On essays over 1,000 words, place one high-signal chart, diagram, or clean screenshot every 2 to 4 sections.

## 2. Cover Image Spec (`1500x600`, Exact `5:2`)

- **Dimensions:** Exact `1500 x 600 px` (`2.5:1` / `5:2` aspect ratio), saved as PNG or high-quality JPEG (quality 95). Taller ratios (`16:9` or `2:1`) are center-cropped by X Articles, clipping banners and bottom edges.
- **Safe margins:** Keep headlines, badges, faces, and focal elements at least `24 px` inside top and bottom edges and `40 px` inside left and right edges.
- **Zero heavy black letterbox bars:** Fill the full vertical canvas cleanly. Do not place text footers near the bottom edge.
- **Inspect at full resolution:** Check every rendered word for exact spelling and verify any technical diagram details match the article claims verbatim.
- **Deterministic fixes over full regeneration:** Crop bars, pad backgrounds, and resize with Lanczos deterministically in code whenever making layout tweaks so approved artwork never drifts.

## 3. Pre-Publish Preview QA

Before requesting operator publish approval, inspect X's **Preview** mode and verify:

- Every major section title is visibly larger and cleanly separated from body copy below it.
- Zero literal markdown tokens (`#`, `**`, `>`) leaked into rendered text.
- Cover banner renders cleanly at `5:2` with zero clipping or awkward crop.
- Inline links resolve to the intended `https:` pages, and every attached chart carries legible labels in dark mode.

## 4. Read-Only Post-Publish Lock Checklist

After the operator approves and publishes the article:

1. Confirm the live article URL returns HTTP 200 and loads cleanly while signed out or in a read-only view.
2. Confirm the timeline auto-share post appeared on the profile with the intact `5:2` cover preview and exact title.
3. Archive the final approved markdown, cover image checksum, and live article URL in the local workspace.
4. Do not silently edit a published article to tweak wording after sharing without explicit operator approval.
