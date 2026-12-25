# Screenshot Captures

Public screenshots stored under `docs/captures/` are captured from the **5-bay Optical Holo v64 / Mission Control** cockpit (Cavalier v1.2; v64 refresh pending verification) (`1 Chat | 2 Social | 3 Projects | 4 Fleet | 5 Deck`) against a **disposable temporary SQLite database and synthetic demo persona** (`@demo_builder`, modeled on `cavalier/config/persona.example.json`). Zero live accounts, private posts, personal names, tokens, or LAN IPs appear in any capture.

## Capture Set

| File | Viewport | Bay | Description |
| --- | --- | --- | --- |
| `docs/captures/engage-desk.png` | `1440x900` | 2 Social (Inbox) | Optical Holo Swipe Deck with synthetic `@systems_peer` mention and Reply Draft composer |
| `docs/captures/studio-article-5x2.png` | `1440x900` | 2 Social (Studio) | X Article Studio mode with `1500x600` (`5:2`) cover validator, `#` single-H1 mobile indicator, sequential reply-chain copy, and 10-check preflight LEDs |
| `docs/captures/studio-reply-chain.png` | `1440x900` | 2 Social (Studio) | Visual Thread Rail and Post / Thread composer with 10-check voice, AI-slop, and claims receipt LED inspector |
| `docs/captures/operations-2d.png` | `1440x900` | 4 Fleet | Optical Holo 3D Spatial Fleet stage with synthetic CPU/RAM/thermal/Disk gauges, zero budget leakage, and 2D/3D toggle |
| `docs/captures/mobile-engage.png` | `390x844` (2x DPR) | 2 Social (mobile) | Mobile thumb dock, Metrics row cleanly above `+New Post`, Swipe Deck, `touch-action: manipulation`, and `0px` horizontal overflow |

## Verification Summary

- Cavalier v1.2 / Optical Holo `v64` verification status: pending verifier/security-auditor closeout (final `v64` test count, `cavalier-mfd-v64` stamp, sleeping WoL radar / Node Action Card / CLI Mission Runner captures, and audit SHA).
- Prior verified Optical Holo `v63b` baseline: verified live (`sw.js` `cavalier-mfd-v63b`, `287` passing offline tests: `265` Python + `22` Nod TypeScript, audited runtime `d2c8ddd3` `CLEAN_PASS`).
- Prior verified `v61` baseline: `20/20` console endpoints matched, `7/7` compact `cavalier_*` MCP facade tools (+ `52+` legacy tools with `token_split=true`), `sw.js` `cavalier-mfd-v61` (`cache-control: no-cache`), `46/46` `?v=58` ES module references (`0` skew).
- Current `v1.2` / `v64` surface adds **3D Holo Radar WoL controls & Node Action Card**, **CLI Agent Mission Runner** (`Read-Only Deep Dive` + `Isolated Worktree Patch`), **Living Dossier Deep Dive**, `/wake` & `/cli` slash commands, expanded `cavalier_fleet` Trust allowlist, and **11 public skills** (including `fleet-wol-and-cli-dispatch`).
- Horizontal overflow: `0px` across all 5 desktop bays (`1440x900`) and all 5 mobile bays (`390x844`).
- Automated offline test suite backing `docs/badges/build.svg`: pending final `v64` verifier stamp (prior `v63b` baseline was `333 passing`).
- Every PNG re-saved via Pillow with EXIF/metadata stripped.

## Reproduction Notes

1. Start `cavalier.console` against a fresh temporary SQLite DB with `CAVALIER_DISABLE_BACKGROUND_WORKERS=1`, empty/nonexistent `CAVALIER_BUDGET_LEDGER_PATH`, and synthetic persona JSON.
2. Run headless Chromium via Playwright (`playwright` optional extra) at `1440x900` and `390x844`.
3. Re-save every captured PNG via Pillow to strip EXIF/metadata before committing to `docs/captures/`.
