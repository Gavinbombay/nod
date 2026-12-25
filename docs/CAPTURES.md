# Screenshot Captures

Public screenshots stored under `docs/captures/` are captured from **Optical Holo v76** (`1 Chat | 2 Social | 3 Projects | 4 Fleet | 5 Deck`) using **synthetic `@demo_builder` mock data only** (zero live accounts, private posts, personal names, tokens, MAC addresses, or LAN IPs). Every PNG is stripped of all metadata chunks (`tEXt`, `iTXt`, `zTXt`, `eXIf`; verified `meta_chunks=[]`).

## Optical Holo v76 Capture Set (Current)

| File | Viewport | Surface | Description |
| --- | --- | --- | --- |
| `docs/captures/holo-queue-audit-v76.png` | `1440x900` | Social Queue Audit Modal | Read-only `GET /api/social/queue-audit` modal with `Ready`/`Warning`/`Missing Evidence`/`Failed` pills, `Zero writes / Read-only · 0.6ms`, finding chips (`gate · field · status (count)`), and `Open in Studio` buttons |
| `docs/captures/holo-cli-templates-v76.png` | `1440x900` | CLI Agent Mission Runner | Compact `28px` `MISSION_TEMPLATES` pill bar (`Audit Diff`, `Check Tests`, `Fleet Probe`, `Blinded Council`), form-fill-only notice, launch buttons above fold, and `Load into Form` replay control |

## Archived Earlier Captures

- **Optical Holo v73:** `holo-stage-ops-v73.png`, `holo-command-palette-v73.png`, `holo-compare-sim-v73.png` (`meta_chunks=[]`).
- **Optical Holo v66:** `holo-stage-v66.png`, `holo-cli-council-v66.png`, `holo-automations-v66.png`, `holo-mobile-v66.png` (`meta_chunks=[]`).
- **Optical Holo v61/v62:** `engage-desk.png`, `studio-article-5x2.png`, `studio-reply-chain.png`, `operations-2d.png`, `mobile-engage.png`.

## Verification Summary

- Cavalier baseline checks (`AUDIT.md`): **`430` Cavalier checks** (`363` Python `unittest` + `22` Nod TS + `7` `diffuser-powerd` + `38` JS `node --check`, `oxlint 0/0` across all `10` core files).
- Rounds 9 to 11 Codex Luna delta audits (`60ec1b07..73710b6d`): **`CLEAN_PASS`** (`0/0/0/0/0/0`). Round 12 UI (`6b2d5e9a`, `R12-B` Winner Fork B `32e68ca4`): pending `r12-luna-delta`.
- Zero PNG metadata chunks (`meta_chunks=[]`) and manual pixel inspection verified on both v76 captures.

## Reproduction Notes

1. Serve `cavalier/ui/` on loopback (`127.0.0.1`) with Playwright route interception supplying synthetic `@demo_builder` mock JSON for `/api/*` (zero live backend/DB data required).
2. Capture at `1440x900` via headless Chromium (`--use-gl=swiftshader` for WebGL rendering).
3. Re-save every captured PNG via Pillow with clean RGB buffer copy (`info_keys=[]`) and verify zero `tEXt`/`iTXt`/`zTXt`/`eXIf` chunks before committing.
