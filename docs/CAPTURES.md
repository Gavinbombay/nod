# Screenshot Captures

Public screenshots stored under `docs/captures/` are captured from **Optical Holo v73** (`1 Chat | 2 Social | 3 Projects | 4 Fleet | 5 Deck`) using **synthetic `@demo_builder` mock data only** (zero live accounts, private posts, personal names, tokens, MAC addresses, or LAN IPs). Every PNG is stripped of all metadata chunks (`tEXt`, `iTXt`, `zTXt`, `eXIf`; verified `meta_chunks=[]`).

## Optical Holo v73 Capture Set (Current)

| File | Viewport | Surface | Description |
| --- | --- | --- | --- |
| `docs/captures/holo-stage-ops-v73.png` | `1440x900` | Optical Holo Stage | Default 3D Stage with right context wing Operations & Attention (`brief.ops`) and Thermal Guard status |
| `docs/captures/holo-command-palette-v73.png` | `1440x900` | Unified Command Palette | `Cmd/Ctrl+K` palette with `CASE`/`COUNCIL`/`RCPT`/`RUNBOOK`/`NODE`/`SKILL` badges, fail-closed `nav_only === true` indexing, and updated placeholder |
| `docs/captures/holo-compare-sim-v73.png` | `1440x900` | Automations & Dossiers | `All`/`OPEN`/`STAGED`/`APPROVED` dossier filter chips, Zero-Write Heartbeat Simulator output, and PR Review Checklist |

## Archived Earlier Captures

- **Optical Holo v66:** `holo-stage-v66.png`, `holo-cli-council-v66.png`, `holo-automations-v66.png`, `holo-mobile-v66.png` (`meta_chunks=[]`).
- **Optical Holo v61/v62:** `engage-desk.png`, `studio-article-5x2.png`, `studio-reply-chain.png`, `operations-2d.png`, `mobile-engage.png`.

## Verification Summary

- Cavalier baseline checks (`AUDIT.md`): **`417` Cavalier checks** (`351` Python `unittest` + `22` Nod TS + `7` `diffuser-powerd` + `37` JS `node --check`).
- Rounds 3 to 7 Codex Luna delta audits (`009599d9..13c0fd2d`): **`CLEAN_PASS`** (`0/0/0/0/0/0`). Round 8 (`1311a051`): `0` confirmed vulns (`HYGIENE_NOTE` fixed in `94cc7031`, pending `r9-luna-delta`).
- Zero PNG metadata chunks (`meta_chunks=[]`) and manual pixel inspection verified on all 3 v73 captures.

## Reproduction Notes

1. Serve `cavalier/ui/` on loopback (`127.0.0.1`) with Playwright route interception supplying synthetic `@demo_builder` mock JSON for `/api/*` (zero live backend/DB data required).
2. Capture at `1440x900` via headless Chromium (`--use-gl=swiftshader` for WebGL stage rendering).
3. Re-save every captured PNG via Pillow with clean RGB buffer copy (`info_keys=[]`) and verify zero `tEXt`/`iTXt`/`zTXt`/`eXIf` chunks before committing.
