# Upstream Workflow Cleanup Manifest

When assembling this public fork from upstream `n8n-io/nod` (`47407008`), remove or disable upstream release, signing, desktop, and telemetry workflows inside `.github/workflows/` so fork pushes never fail on missing upstream secrets or trigger unintended external jobs.

## Keep

- `.github/workflows/ci.yml` (replaced by this fork's offline-safe Python + Node 24 + Hygiene CI workflow)

## Remove or Disable from Upstream `n8n-io/nod`

- `dependabot-auto-merge.yml` (auto-merge tied to upstream repo permissions)
- `desktop-release.yml` (requires upstream signing/notarization secrets)
- `docs.yml` (publishes to upstream docs host)
- `evals.yml` (requires upstream API keys and hosted eval infra)
- `linux-desktop.yml` (upstream Electron/desktop packaging)
- `pr-author-label.yml` (upstream org labeling)
- `pr-title.yml` (upstream PR convention check)
- `prepare-desktop-release.yml` (upstream release prep secrets)
- `recover-desktop-release.yml` (upstream release recovery secrets)
- `security.yml` (evaluate separately; remove if tied to upstream org scanners)
- `self-host-bundle.yml` (upstream release bundle publishing)
