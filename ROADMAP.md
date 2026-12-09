# Roadmap

Active and upcoming work for `homesrvctl`. Shipped release history lives in [`CHANGELOG.md`](CHANGELOG.md); layer boundaries and invariants live in [`ARCHITECTURE.md`](ARCHITECTURE.md).

## Current Priorities

### 1. Release & Distribution Maturity
**Status:** ongoing

- Cut `v0.6.0` (and focused follow-ups) to ship the accumulated unreleased slices to PyPI and GitHub Releases.
- Keep `uv build`, streamlined Python 3.14 CI (`ci.yml`), path-filtered container checks, and [`RELEASING.md`](RELEASING.md) aligned.

### 2. VPS & Multi-Root Operational Alignment
**Status:** in progress

- Shipped: Docker Compose `cloudflared` first-class runtime support, loopback-locked Traefik bootstrap, Debian/Ubuntu server framing, and unified Compose filename discovery (`docker-compose.yml/yaml`, `compose.yml/yaml`).
- Next:
  - Extend `apps_root` support beyond `homesrvctl sites` to `list`, `up`/`down`/`restart`/`doctor`, `refresh`, `observe`, `ports list`, and the TUI where appropriate.
  - Handle private / Tailscale-only stacks (e.g., `*.internal`) gracefully in `doctor` and Cloudflare/SES observers without false public-DNS/HTTPS failures.
  - Refresh aging scaffold base images (`python`, `ruby`, `rust`, `postgres`, `debian`) where needed.

### 3. Control Plane Persistence & Daemon Runtime
**Status:** in progress

- Shipped: SQLite state store (`db`, `refresh`), cache-aware `list`/TUI, read-only daemon + systemd lifecycle (`daemon`), local/Cloudflare/SES read-only observers (`observe`), foreground saved-plan OpenTofu mail workspaces (`infra`), operation history (`operations`), and read-only site catalog + operation planning (`sites`).
- Remaining (only if warranted by actual VPS operations):
  - Evaluate which control-plane pieces (OpenTofu/SES/daemon) should expand vs. stay minimal.
  - Surface catalog/observer/operation state in the TUI or an optional local API/web client reusing `homesrvctl/services/` and `homesrvctl/state/`.
  - Design explicit approval/safety/retry semantics before any background or queued mutation execution.

### 4. Existing App Adoption & Hosting Wrappers
**Status:** in progress

- Shipped: read-only `app detect` and non-invasive `app wrap` for static directories and Dockerfile sources.
- Remaining:
  - Optional `app adopt` flow (including existing Compose file adoption) once ownership rules are clear.
  - Surface `app detect` / `app wrap` in the TUI if useful.

### 5. Cloudflare & Mail Control-Plane Extensions
**Status:** in progress / proposed

- Shipped: read-only Cloudflare DNS/zone/tunnel observation, read-only AWS SES outbound observation, and OpenTofu SES + Cloudflare DNS workspace rendering/planning/saved-plan apply.
- Candidate follow-ups (keep read-focused first, avoid becoming a broad cloud console):
  - Domain delegation/onboarding preflight checks and richer tunnel API visibility.
  - Cloudflare Access / Email Routing inspection.
  - Narrow mail administration commands if needed beyond OpenTofu.

### 6. Scaffold Surface Consolidation
**Status:** planned

- Keep `homesrvctl/template_catalog.py` as the single source of truth for app templates, TUI choices, and packaging checks.
- Keep `site init` (minimal 2-file static scaffold) distinct from `app init --template static` (nginx + starter assets + healthcheck) unless a concrete simplification justifies merging them.
