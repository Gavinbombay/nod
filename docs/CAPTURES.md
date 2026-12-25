# Screenshot Captures

Public screenshots stored under `docs/captures/` are captured from the **5-bay Optical Holo v66 / Mission Control** cockpit (`1 Chat | 2 Social | 3 Projects | 4 Fleet | 5 Deck`) against a **disposable temporary SQLite database and synthetic demo persona** (`@demo_builder`, modeled on `cavalier/config/persona.example.json`). Zero live accounts, private posts, personal names, tokens, MAC addresses, or LAN IPs appear in any capture.

## Optical Holo v66 Capture Set (Pixel-Audited, Metadata-Stripped)

| File | Viewport | Dimensions / Size | Description |
| --- | --- | --- | --- |
| `docs/captures/holo-stage-v66.png` | `1440x900` | `1440x900` RGB, `877,795 B` (`info_keys=[]`) | Default Optical Holo v66 3D Stage with radar topology, sleeping WoL node state, and right context wing |
| `docs/captures/holo-cli-council-v66.png` | `1440x900` | `1440x900` RGB, `361,289 B` (`info_keys=[]`) | CLI Agent Mission Runner with live redacted tail, bounded diff viewer, and 2-Wave Blinded Council (`COUNCIL-<hex>`) |
| `docs/captures/holo-automations-v66.png` | `1440x900` | `1440x900` RGB, `359,144 B` (`info_keys=[]`) | GitHub Automations & Living Dossiers dock with quiet `NO_REPLY` runbooks and byte-bound SHA-256 approvals |
| `docs/captures/holo-mobile-v66.png` | `390x844` | `390x844` RGB, `188,686 B` (`info_keys=[]`) | Mobile Optical Holo v66 layout with bottom thumb dock and `0px` horizontal overflow |

## Earlier Reference Captures

| File | Viewport | Bay | Description |
| --- | --- | --- | --- |
| `docs/captures/engage-desk.png` | `1440x900` | 2 Social (Inbox) | Optical Holo Swipe Deck with synthetic `@systems_peer` mention and Reply Draft composer |
| `docs/captures/studio-article-5x2.png` | `1440x900` | 2 Social (Studio) | X Article Studio mode with `1500x600` (`5:2`) cover validator, `#` single-H1 mobile indicator, sequential reply-chain copy, and 10-check preflight LEDs |
| `docs/captures/studio-reply-chain.png` | `1440x900` | 2 Social (Studio) | Visual Thread Rail and Post / Thread composer with 10-check voice, AI-slop, and claims receipt LED inspector |
| `docs/captures/operations-2d.png` | `1440x900` | 4 Fleet | Optical Holo 3D Spatial Fleet stage with synthetic CPU/RAM/thermal/Disk gauges, zero budget leakage, and 2D/3D toggle |
| `docs/captures/mobile-engage.png` | `390x844` (2x DPR) | 2 Social (mobile) | Mobile thumb dock, Metrics row cleanly above `+New Post`, Swipe Deck, `touch-action: manipulation`, and `0px` horizontal overflow |

## Verification Summary

- Optical Holo `v66` captures verified on disk with `0` PNG metadata chunks (`info_keys=[]` via Pillow).
- Round 2 security delta audit (`r2-luna-delta`, `070a9e4a..11a269a1`): **`CLEAN_PASS`** (`0` Critical, `0` High, `0` Medium, `0` Low, `0` Info, `0` Needs Validation; test fixture scrubbed at `fae0f0d1`).
- Prior verified baselines: Cavalier v1.2 / Optical Holo `v64` (`c21bc375`, `CLEAN_PASS`, `333` passing offline tests); Optical Holo `v63b` (`d2c8ddd3`, `CLEAN_PASS`, `287` passing offline tests).
- Final Round 3 test-count stamp and closing audit SHA are updated by `@sec-auditor` / coordinator upon Round 3 closeout.

## Reproduction Notes

1. Start `cavalier.console` against a fresh temporary SQLite DB with `CAVALIER_DISABLE_BACKGROUND_WORKERS=1`, empty/nonexistent `CAVALIER_BUDGET_LEDGER_PATH`, and synthetic persona JSON.
2. Run headless Chromium via Playwright (`playwright` optional extra) at `1440x900` and `390x844`.
3. Re-save every captured PNG via Pillow to strip EXIF/metadata chunks (`info_keys=[]`) before committing to `docs/captures/`.
