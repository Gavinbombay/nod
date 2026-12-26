# Screenshot Captures

Public screenshots stored under `docs/captures/` are captured from **Optical Holo v88** (`1 Chat | 2 Social | 3 Projects | 4 Fleet | 5 Deck`, Cavalier v1.25) using **synthetic `@demo_builder` mock data only** (zero live accounts, private posts, personal names, tokens, MAC addresses, or LAN IPs). Every PNG across the entire directory (`18/18`) is audited by raw PNG chunk parser confirming zero `tEXt`, `zTXt`, `iTXt`, `eXIf`, or `tIME` chunks (`RAW_BAD_CHUNKS=0`, `meta=[]`).

## Optical Holo v88 Capture Set (Current)

| File | Viewport | Surface | Description |
| --- | --- | --- | --- |
| `docs/captures/holo-mobile-schedule-audit-v88.png` | `390x844` (2x DPR, `780x1688`) | Mobile Automations / Schedule Audit | Read-only `Schedule Audit (24h, America/St_Johns)` summary with `UTC epoch match`, `Matched 1`, `Missed 0`, `Quiet suppressed 1`, `Halted suppressed 0`, `Duplicates 0`, single-row 6-tab dock (`Ops` label), and `0px` horizontal overflow |

## Archived Earlier Captures (`RAW_BAD_CHUNKS=0`, `meta=[]` Verified)

- **Optical Holo v85:** `holo-mobile-studio-v85.png`.
- **Optical Holo v82:** `holo-mobile-chat-v82.png`.
- **Optical Holo v78:** `holo-remediation-guide-v78.png`.
- **Optical Holo v76:** `holo-queue-audit-v76.png`, `holo-cli-templates-v76.png`.
- **Optical Holo v73:** `holo-stage-ops-v73.png`, `holo-command-palette-v73.png`, `holo-compare-sim-v73.png`.
- **Optical Holo v66:** `holo-stage-v66.png`, `holo-cli-council-v66.png`, `holo-automations-v66.png`, `holo-mobile-v66.png`.
- **Optical Holo v61/v62:** `engage-desk.png`, `studio-article-5x2.png`, `studio-reply-chain.png`, `operations-2d.png`, `mobile-engage.png`.

## Verification Summary

- Cavalier baseline checks (`AUDIT.md`): **`464` Cavalier checks** (`397` Python `unittest` + `22` Nod TS + `7` `diffuser-powerd` + `38` JS `node --check`, `oxlint 0/0` across ALL `10` core files).
- Rounds 23 to 25 Codex Luna delta audits (`dcaec0c4..6c40d137`): **3 consecutive `CLEAN_PASS`** (`r23-luna-delta` `904256e1`, `r24-luna-deep` `8865c4c4`, `r25-luna-delta` `6c40d137`), all `0/0/0/0/0/0` with `validators_passed: true`.
- `18/18` PNGs in `docs/captures/` verified `RAW_BAD_CHUNKS=0` and `meta=[]`; `holo-mobile-schedule-audit-v88.png` manually pixel-inspected (`0px` horizontal overflow).

## Reproduction Notes

1. Serve `cavalier/ui/` on loopback (`127.0.0.1`) with Playwright route interception supplying synthetic `@demo_builder` mock JSON for `/api/*` (zero live backend/DB data required).
2. Capture at `390x844` (2x DPR) or `1440x900` via headless Chromium (`--use-gl=swiftshader` for WebGL rendering).
3. Re-save every captured PNG via Pillow with clean RGB buffer copy (`info_keys=[]`) and verify zero `tEXt`/`zTXt`/`iTXt`/`eXIf`/`tIME` chunks before committing.
