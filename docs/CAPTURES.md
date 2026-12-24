# Screenshot Captures

Public screenshots stored under `docs/captures/` are captured from the full Optical Holo v56 cockpit against a **disposable temporary SQLite database and synthetic demo persona** (`@demo_builder`, modeled on `cavalier/config/persona.example.json`). Zero live accounts, private posts, personal names, tokens, or LAN IPs appear in any capture.

## Capture Set

| File | Viewport | Bay | Description |
| --- | --- | --- | --- |
| `docs/captures/engage-desk.png` | `1440x900` | Social (Inbox) | Optical Holo Swipe Deck with synthetic `@systems_peer` mention and Reply Draft composer |
| `docs/captures/studio-article-5x2.png` | `1440x900` | Social (Studio) | X Article Studio mode with `1500x600` (`5:2`) cover validator, `#` headings, and 10-check preflight LEDs |
| `docs/captures/studio-reply-chain.png` | `1440x900` | Social (Studio) | Post / Thread composer with 10-check voice, AI-slop, and claims receipt LED inspector |
| `docs/captures/operations-2d.png` | `1440x900` | Fleet | Optical Holo 3D Fleet Topology stage with host CPU/RAM/thermal/NPU gauges and 2D/3D toggle |
| `docs/captures/mobile-engage.png` | `390x844` (2x DPR) | Social (mobile) | Mobile thumb dock, Swipe Deck, `touch-action: manipulation`, and `0px` horizontal overflow |

## Verification Summary

- Side-by-side parity gate vs baseline services: `20/20` console endpoints matched (`0` missing keys), `7/7` compact MCP facade tools matched, `3/3` GPUs reported, `0` skewed `?v=` asset versions (all `?v=56`).
- Horizontal overflow: `0px` across all 5 desktop bays (`1440x900`) and all 5 mobile bays (`390x844`).
- Automated offline test suite backing `docs/badges/build.svg`: `202` Python unit tests + `22` Nod hardening/trust tests = `224 passing`.

## Reproduction Notes

1. Start `cavalier.console` against a fresh temporary SQLite DB with `CAVALIER_DISABLE_BACKGROUND_WORKERS=1` and synthetic persona JSON.
2. Run headless Chromium via Playwright (`playwright` optional extra) at `1440x900` and `390x844`.
3. Re-save every captured PNG via Pillow to strip EXIF/metadata before committing to `docs/captures/`.
