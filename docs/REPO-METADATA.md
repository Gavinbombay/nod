# Repository Metadata

Canonical GitHub settings for the public custom fork (`https://github.com/Gavinbombay/Cavalier`, renamed in-place from fork `Gavinbombay/nod` while preserving upstream `n8n-io/nod` provenance).

## About Description

Cavalier: custom fork of Nod with a 5-bay Optical Holo smoked-glass cockpit, sequential verified reply chains, 10-check preflight, and quiet daily metrics.

## Topics

- `ai-agents`
- `mcp`
- `local-first`
- `self-hosted`
- `social-workbench`
- `human-in-the-loop`
- `typescript`
- `python`
- `playwright`
- `open-source`

## Brand Assets and Badge Provenance

All imagery and badges are self-hosted inside the repository with zero external badge trackers or remote SVG URLs:

| Asset | Dimensions | Format | Notes |
| --- | --- | --- | --- |
| `docs/assets/cavalier-mark.png` | `512x512` (rendered `88px` wide) | RGBA PNG | Zero-text geometric emblem, metadata stripped |
| `docs/assets/cavalier-hero.jpg` | `1600x900` (`16:9`) | RGB JPEG | Zero-text obsidian/brass editorial banner, EXIF stripped |
| `docs/social-preview.png` | `1280x640` (`< 1 MB`) | RGB PNG | GitHub Settings > General > Social preview, metadata stripped |
| `docs/badges/license.svg` | `146x26` | Local SVG | Apache-2.0 |
| `docs/badges/build.svg` | `136x26` | Local SVG | Automated test pass count (updated by verifier) |
| `docs/badges/security-audit.svg` | `166x26` | Local SVG | Security audit verdict (updated after audit run) |

## GitHub Settings Checklist

- Upload `docs/social-preview.png` under **Settings > General > Social preview**.
- Apply the About description and topics listed above via `gh repo edit`.
- Enable **Private vulnerability reporting** under **Settings > Code security**.
- Disable upstream desktop/release workflows (see [WORKFLOW-CLEANUP.md](WORKFLOW-CLEANUP.md)) so only `.github/workflows/ci.yml` executes on fork pushes.
