# Screenshot Captures

Public screenshots stored under `docs/captures/` are captured from **Optical Holo v85** (`1 Chat | 2 Social | 3 Projects | 4 Fleet | 5 Deck`, Cavalier v1.22) using **synthetic `@demo_builder` mock data only** (zero live accounts, private posts, personal names, tokens, MAC addresses, or LAN IPs). Every PNG across the entire directory (`17/17`) is stripped of all metadata chunks (`tEXt`, `iTXt`, `zTXt`, `eXIf`; verified `meta=[]`).

## Optical Holo v85 Capture Set (Current)

| File | Viewport | Surface | Description |
| --- | --- | --- | --- |
| `docs/captures/holo-mobile-studio-v85.png` | `390x844` (2x DPR, `780x1688`) | Mobile Social / Studio (Pass 3) | Clamped `minmax(0,1fr)` mobile Studio layout with `Queue Audit`, `+ New Post`, `Tools`, single-row 6-tab dock (`Ops` label), and `0px` horizontal overflow |

## Archived Earlier Captures (`meta=[]` Verified)

- **Optical Holo v82:** `holo-mobile-chat-v82.png`.
- **Optical Holo v78:** `holo-remediation-guide-v78.png`.
- **Optical Holo v76:** `holo-queue-audit-v76.png`, `holo-cli-templates-v76.png`.
- **Optical Holo v73:** `holo-stage-ops-v73.png`, `holo-command-palette-v73.png`, `holo-compare-sim-v73.png`.
- **Optical Holo v66:** `holo-stage-v66.png`, `holo-cli-council-v66.png`, `holo-automations-v66.png`, `holo-mobile-v66.png`.
- **Optical Holo v61/v62:** `engage-desk.png`, `studio-article-5x2.png`, `studio-reply-chain.png`, `operations-2d.png`, `mobile-engage.png`.

## Verification Summary

- Cavalier baseline checks (`AUDIT.md`): **`443` Cavalier checks** (`376` Python `unittest` + `22` Nod TS + `7` `diffuser-powerd` + `38` JS `node --check`, `oxlint 0/0` across ALL `10` core files).
- Rounds 20 to 22 Codex Luna delta audits (`3c2061f2..8daf4523`): **3 consecutive `CLEAN_PASS`** (`r20-luna-delta` `e5195e42`, `r21-luna-delta` `be5fbe08`, `r22-luna-delta` `8daf4523`), all `0/0/0/0/0/0` with `validators_passed: true`.
- `17/17` PNGs in `docs/captures/` verified `meta=[]`, and `holo-mobile-studio-v85.png` manually pixel-inspected (`0px` horizontal overflow).

## Reproduction Notes

1. Serve `cavalier/ui/` on loopback (`127.0.0.1`) with Playwright route interception supplying synthetic `@demo_builder` mock JSON for `/api/*` (zero live backend/DB data required).
2. Capture at `390x844` (2x DPR) or `1440x900` via headless Chromium (`--use-gl=swiftshader` for WebGL rendering).
3. Re-save every captured PNG via Pillow with clean RGB buffer copy (`info_keys=[]`) and verify zero `tEXt`/`iTXt`/`zTXt`/`eXIf` chunks before committing.
