# Screenshot Captures

Public screenshots stored under `docs/captures/` are captured from **Optical Holo v91** (`1 Chat | 2 Social | 3 Projects | 4 Fleet | 5 Deck`, Cavalier v1.28) using **synthetic `@demo_builder` mock data only** (zero live accounts, private posts, personal names, tokens, MAC addresses, or LAN IPs). Every PNG across the entire directory (`19/19`) is audited by raw PNG chunk parser confirming zero `tEXt`, `zTXt`, `iTXt`, `eXIf`, or `tIME` chunks (`RAW_BAD_CHUNKS=0`, `meta=[]`).

## Optical Holo v91 Capture Set (Current)

| File | Viewport | Surface | Description |
| --- | --- | --- | --- |
| `docs/captures/holo-desktop-palette-v91.png` | `1440x900` | Command Palette (`Ctrl+K`) | 4 `NAV` (`nav_only: true`) inspector quick-jumps (`Fleet Runway`, `Schedule Audit`, `Runbook Health`, `Receipts Audit`) alongside theme toggles |

## Archived Earlier Captures (`RAW_BAD_CHUNKS=0`, `meta=[]` Verified)

- **Optical Holo v88:** `holo-mobile-schedule-audit-v88.png`.
- **Optical Holo v85:** `holo-mobile-studio-v85.png`.
- **Optical Holo v82:** `holo-mobile-chat-v82.png`.
- **Optical Holo v78:** `holo-remediation-guide-v78.png`.
- **Optical Holo v76:** `holo-queue-audit-v76.png`, `holo-cli-templates-v76.png`.
- **Optical Holo v73:** `holo-stage-ops-v73.png`, `holo-command-palette-v73.png`, `holo-compare-sim-v73.png`.
- **Optical Holo v66:** `holo-stage-v66.png`, `holo-cli-council-v66.png`, `holo-automations-v66.png`, `holo-mobile-v66.png`.
- **Optical Holo v61/v62:** `engage-desk.png`, `studio-article-5x2.png`, `studio-reply-chain.png`, `operations-2d.png`, `mobile-engage.png`.

## Verification Summary

- Cavalier baseline checks (`AUDIT.md`): **`478` Cavalier checks** (`411` Python `unittest` + `22` Nod TS + `7` `diffuser-powerd` + `38` JS `node --check`, `oxlint 0/0` across ALL `10` core files).
- Rounds 26 to 28 Codex Luna audits: `r26-luna-delta` **`CLEAN_PASS`** (`e17419d7`), `r27-luna-delta` + `r27-luna-hygiene` **`CLEAN_PASS`** (`ec76f8b6`), `r28-luna-hotfix` (`52467bb8`) pending.
- `19/19` PNGs in `docs/captures/` verified `RAW_BAD_CHUNKS=0` and `meta=[]`; `holo-desktop-palette-v91.png` manually pixel-inspected.

## Reproduction Notes

1. Serve `cavalier/ui/` on loopback (`127.0.0.1`) with Playwright route interception supplying synthetic `@demo_builder` mock JSON for `/api/*` (zero live backend/DB data required).
2. Capture at `1440x900` or `390x844` (2x DPR) via headless Chromium (`--use-gl=swiftshader` for WebGL rendering).
3. Re-save every captured PNG via Pillow with clean RGB buffer copy (`info_keys=[]`) and verify zero `tEXt`/`zTXt`/`iTXt`/`eXIf`/`tIME` chunks before committing.
