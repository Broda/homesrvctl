# Roadmap

Active and upcoming work for `homesrvctl`. Shipped release history lives in [`CHANGELOG.md`](CHANGELOG.md); layer boundaries and invariants live in [`ARCHITECTURE.md`](ARCHITECTURE.md).

## Current Priorities

### 1. Release & Distribution Maturity
**Status:** ongoing

- Cut `v0.6.0` (and focused follow-ups) to ship the accumulated unreleased slices to PyPI and GitHub Releases.
- Keep `uv build`, streamlined Python 3.14 CI (`ci.yml`), path-filtered container checks, and [`RELEASING.md`](RELEASING.md) aligned.

### 2. VPS & Multi-Root Operational Alignment
**Status:** shipped (unreleased)

- Shipped:
  - Docker Compose `cloudflared` first-class runtime support, loopback-locked Traefik bootstrap, Debian/Ubuntu server framing, and unified Compose filename discovery (`docker-compose.yml/yaml`, `compose.yml/yaml`).
  - `apps_root` support across core stack commands (`list`, `up`/`down`/`restart`/`cleanup`, `doctor`, `refresh`, `observe`, `ports list`, `config show --stack`, and the TUI).
  - Private / internal / Tailscale-only stack handling (`*.internal`, `*.ts.net`, `exposure: internal`, `public: false`, non-hostname `apps_root` apps) in `doctor`, Cloudflare/SES observers, and TUI.
  - Refreshed scaffold base images and dependencies (`python:3.14-alpine`, `ruby:3.4-alpine`, `node:24.24.0-alpine`, React 19 / Vite 8, `rust:1.100-trixie`, `debian:trixie-slim`, `postgres:17-alpine`).

### 3. Control Plane Persistence & Daemon Runtime
**Status:** in progress

- Shipped: SQLite state store (`db`, `refresh`), cache-aware `list`/TUI, read-only daemon + systemd lifecycle (`daemon`), local/Cloudflare/SES read-only observers (`observe`), operation history (`operations`), and read-only site catalog + operation planning (`sites`).
- Remaining (only if warranted by actual VPS operations):
  - Evaluate which control-plane pieces (SES observer / daemon / operations) should expand vs. stay minimal.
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

- Shipped: read-only Cloudflare DNS/zone/tunnel observation and read-only AWS SES outbound observation.
- Candidate follow-ups (keep read-focused first, avoid becoming a broad cloud console):
  - Domain delegation/onboarding preflight checks and richer tunnel API visibility.
  - Cloudflare Access / Email Routing inspection.

### 6. Scaffold Surface Consolidation
**Status:** planned

- Keep `homesrvctl/template_catalog.py` as the single source of truth for app templates, TUI choices, and packaging checks.
- Keep `site init` (minimal 2-file static scaffold) distinct from `app init --template static` (nginx + starter assets + healthcheck) unless a concrete simplification justifies merging them.
