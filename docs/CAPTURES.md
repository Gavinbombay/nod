# Screenshot Captures

All public screenshots stored under `docs/captures/` are captured using a **disposable temporary SQLite database and synthetic demo persona** (`@demo_builder`, modeled on `cavalier/config/persona.example.json`). Zero live accounts, private posts, personal names, tokens, or LAN data appear in any capture.

## Capture Set

| File | Viewport | Workspace | Description |
| --- | --- | --- | --- |
| `docs/captures/engage-desk.png` | `1440x900` | Engage | Social engagement desk with synthetic X queue, 10-check preflight strip, and Approvals drawer |
| `docs/captures/studio-article-5x2.png` | `1440x900` | Studio | X Article composer with `1500x600` (`5:2`) cover slot, `#` heading toolbar, and mobile preview |
| `docs/captures/studio-reply-chain.png` | `1440x900` | Studio | Sequential verified reply-chain thread rail with 280-char fold notch and preflight LED panel |
| `docs/captures/operations-2d.png` | `1440x900` | Operations | 2D-first fleet plates, budget gauges, metrics table, and opt-in 3D Topology toggle |
| `docs/captures/mobile-engage.png` | `390x844` (2x DPR) | Engage (mobile) | Mobile bottom thumb dock with 0px horizontal overflow and 44px+ touch targets |

## Verification Summary

- Horizontal overflow: `0px` on all 4 desktop workspaces (`1440x900`) and mobile Engage (`390x844`).
- Lazy 3D check: `three.module.js`, `spatial-fleet.js`, and `spatial-memory.js` were NOT loaded on initial page load or 2D Operations view.
- Automated offline test suite backing `docs/badges/build.svg`: 196 Python unit tests + 22 Nod hardening/trust tests = `218 passing`.

## Reproduction Notes

1. Start `cavalier.console` against a fresh temporary SQLite DB with synthetic persona JSON and seeded fixtures.
2. Run headless Chromium via Playwright (`playwright` optional extra) at `1440x900` and `390x844`.
3. Re-save every captured PNG via Pillow to strip EXIF/metadata before committing to `docs/captures/`.
4. Verify zero console errors, zero page errors, and `0px` horizontal overflow on every viewport.
