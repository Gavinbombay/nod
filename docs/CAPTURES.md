# Screenshot Captures

Public screenshots stored under `docs/captures/` are captured from **Optical Holo v78** (`1 Chat | 2 Social | 3 Projects | 4 Fleet | 5 Deck`, Cavalier v1.14) using **synthetic `@demo_builder` mock data only** (zero live accounts, private posts, personal names, tokens, MAC addresses, or LAN IPs). Every PNG is stripped of all metadata chunks (`tEXt`, `iTXt`, `zTXt`, `eXIf`; verified `meta_chunks=[]`).

## Optical Holo v78 Capture Set (Current)

| File | Viewport | Surface | Description |
| --- | --- | --- | --- |
| `docs/captures/holo-remediation-guide-v78.png` | `1440x900` | Queue Audit Remediation Guide | Read-only `#queue-audit-modal` with intersecting Status x Gate filters (`claims_receipt_sweep`, `privacy_leak_gate`), allowlisted category chips (`local_path`, `persona_banned_term`), static inline remediation guidance, and `Copy filtered checklist` |

## Archived Earlier Captures

- **Optical Holo v76:** `holo-queue-audit-v76.png`, `holo-cli-templates-v76.png` (`meta_chunks=[]`).
- **Optical Holo v73:** `holo-stage-ops-v73.png`, `holo-command-palette-v73.png`, `holo-compare-sim-v73.png` (`meta_chunks=[]`).
- **Optical Holo v66:** `holo-stage-v66.png`, `holo-cli-council-v66.png`, `holo-automations-v66.png`, `holo-mobile-v66.png` (`meta_chunks=[]`).
- **Optical Holo v61/v62:** `engage-desk.png`, `studio-article-5x2.png`, `studio-reply-chain.png`, `operations-2d.png`, `mobile-engage.png`.

## Verification Summary

- Cavalier baseline checks (`AUDIT.md`): **`432` Cavalier checks** (`365` Python `unittest` + `22` Nod TS + `7` `diffuser-powerd` + `38` JS `node --check`, `oxlint 0/0` across all `10` core files).
- Rounds 12 to 14 Codex Luna delta audits (`73710b6d..4a0dcbee`): **R12 `CLEAN_PASS`** (`6b2d5e9a` / docs `044f49be`), **R13 `CLEAN_PASS`** (`76f28326`), **R14 `CLEAN_PASS`** (`4a0dcbee`), all `0/0/0/0/0/0` with `validators_passed: true`.
- Zero PNG metadata chunks (`meta_chunks=[]`) and manual pixel inspection verified on `holo-remediation-guide-v78.png`.

## Reproduction Notes

1. Serve `cavalier/ui/` on loopback (`127.0.0.1`) with Playwright route interception supplying synthetic `@demo_builder` mock JSON for `/api/*` (zero live backend/DB data required).
2. Capture at `1440x900` via headless Chromium (`--use-gl=swiftshader` for WebGL rendering).
3. Re-save every captured PNG via Pillow with clean RGB buffer copy (`info_keys=[]`) and verify zero `tEXt`/`iTXt`/`zTXt`/`eXIf` chunks before committing.
