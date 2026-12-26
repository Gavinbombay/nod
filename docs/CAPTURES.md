# Screenshot Captures

Public screenshots stored under `docs/captures/` are captured from **Optical Holo v82** (`1 Chat | 2 Social | 3 Projects | 4 Fleet | 5 Deck`, Cavalier v1.19) using **synthetic `@demo_builder` mock data only** (zero live accounts, private posts, personal names, tokens, MAC addresses, or LAN IPs). Every PNG across the entire directory (16/16) is stripped of all metadata chunks (`tEXt`, `iTXt`, `zTXt`, `eXIf`; verified `meta=[]`).

## Optical Holo v82 Capture Set (Current)

| File | Viewport | Surface | Description |
| --- | --- | --- | --- |
| `docs/captures/holo-mobile-chat-v82.png` | `390x844` (2x DPR, `780x1688`) | Mobile Chat (Pass 2) | Zero-overlap thumb-zone composer (`Direct | Challenge | Investigate | Council`, `@ Context`, `Automations`), single-row 6-tab dock with `Ops` mobile label, `0px` horizontal overflow |

## Archived Earlier Captures (`meta=[]` Verified)

- **Optical Holo v78:** `holo-remediation-guide-v78.png`.
- **Optical Holo v76:** `holo-queue-audit-v76.png`, `holo-cli-templates-v76.png`.
- **Optical Holo v73:** `holo-stage-ops-v73.png`, `holo-command-palette-v73.png`, `holo-compare-sim-v73.png`.
- **Optical Holo v66:** `holo-stage-v66.png`, `holo-cli-council-v66.png`, `holo-automations-v66.png`, `holo-mobile-v66.png`.
- **Optical Holo v61/v62:** `engage-desk.png`, `studio-article-5x2.png`, `studio-reply-chain.png`, `operations-2d.png`, `mobile-engage.png`.

## Verification Summary

- Cavalier baseline checks (`AUDIT.md`): **`436` Cavalier checks** (`369` Python `unittest` + `22` Nod TS + `7` `diffuser-powerd` + `38` JS `node --check`, `oxlint 0/0` across ALL `10` core files).
- Rounds 15 to 19 Codex Luna delta audits (`4a0dcbee..8e533d6e`): **5 consecutive `CLEAN_PASS`** (`r15-luna-delta` `d718f1c4`, `r16-luna-delta` `0906a9db`, `r17-luna-delta` `b31955a7`, `r18-luna-delta` `5a9b4c9c`, `r19-luna-delta` `8e533d6e`), all `0/0/0/0/0/0` with `validators_passed: true`.
- `16/16` PNGs in `docs/captures/` verified `meta=[]`, and `holo-mobile-chat-v82.png` manually pixel-inspected (`0px` horizontal overflow).

## Reproduction Notes

1. Serve `cavalier/ui/` on loopback (`127.0.0.1`) with Playwright route interception supplying synthetic `@demo_builder` mock JSON for `/api/*` (zero live backend/DB data required).
2. Capture at `390x844` (2x DPR) or `1440x900` via headless Chromium (`--use-gl=swiftshader` for WebGL rendering).
3. Re-save every captured PNG via Pillow with clean RGB buffer copy (`info_keys=[]`) and verify zero `tEXt`/`iTXt`/`zTXt`/`eXIf` chunks before committing.
