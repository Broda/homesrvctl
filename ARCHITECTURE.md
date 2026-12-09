# Architecture

`homesrvctl` is a module-oriented Python CLI and Textual TUI for operating self-hosted sites and apps on Debian/Ubuntu Linux servers (VPS or home server) behind Cloudflare Tunnel, Traefik, and Docker Compose.

## Operating Model

- **Cloudflare Tunnel** (`cloudflared`) handles public domain ingress. Docker Compose–managed `cloudflared` (`/srv/homesrvctl/cloudflared/compose.yml`) is the default and preferred runtime; systemd and unmanaged processes remain supported fallbacks.
- **Traefik** handles local hostname routing. Bootstrap binds both web (`127.0.0.1:80:80`) and dashboard/API (`127.0.0.1:8081:8080`) ports to loopback only so neither is exposed directly on a public VPS interface.
- **Docker Compose** runs each stack under `sites_root` or `apps_root` (with shared persistent bind mounts under `volumes_root`). Compose discovery recognizes all four standard filenames (`docker-compose.yml`, `docker-compose.yaml`, `compose.yml`, `compose.yaml`) via `homesrvctl/config.py`.
- **Non-root daily operations**: after one-time privileged `bootstrap runtime`, daily scaffolding, domain routing, Docker Compose lifecycle, and TUI actions run as a non-root operator in the `homesrvctl` and `docker` groups.

## Layer Ownership

| Layer | Location | Owns |
|---|---|---|
| CLI surface | `homesrvctl/main.py`, `homesrvctl/commands/` | Typer command tree, flag parsing, text/JSON formatting, orchestration over helpers and services |
| Config & models | `homesrvctl/models.py`, `homesrvctl/config.py`, `homesrvctl/ports.py` | Global config, routing profiles, stack-local `homesrvctl.yml` resolution, unified Compose file discovery, rendered-stack port inspection |
| Cloudflare | `homesrvctl/cloudflare.py` | Cloudflare API client, zone lookup, DNS record planning/upsert/removal, tunnel resolution |
| `cloudflared` | `homesrvctl/cloudflared.py`, `homesrvctl/cloudflared_service.py` | Ingress YAML parsing/reconciliation/validation; Docker Compose & systemd runtime detection, setup alignment, restart/reload/logs |
| Bootstrap | `homesrvctl/bootstrap.py` | Explicit Debian/Ubuntu host bootstrap slices (`assess`, `runtime`, `tunnel`, `wiring`, `validate`) |
| Scaffolds & adoption | `homesrvctl/templates/`, `homesrvctl/template_catalog.py`, `homesrvctl/adoption.py` | Jinja2 rendering, template registry & packaging manifest, read-only source detection, non-invasive hosting wrappers |
| Services | `homesrvctl/services/` | Reusable Typer-independent logic: stack listing/refresh, read-only `site_catalog`, `observers` (local runtime, Cloudflare, SES), read-only `daemon` + systemd unit management, `operations` history, narrow OpenTofu mail `infra` |
| State store | `homesrvctl/state/` | SQLite schema, connection helpers, and store CRUD (`~/.local/share/homesrvctl/homesrvctl.db`) |
| Terminal UI | `homesrvctl/tui/` | Textual app (`app.py`), modal prompts (`prompts.py`), and JSON-backed CLI loader/renderers (`data.py`); lazily imported by `commands/tui_cmd.py` |
| Shared utilities | `homesrvctl/shell.py`, `homesrvctl/utils.py` | Subprocess execution, hostname validation, filesystem helpers, JSON `schema_version` wrapper |

## Design Invariants

- **Authoritative sources vs. cache**: config files, stack directories, and live systems (Docker, `cloudflared`, Cloudflare, AWS) are always authoritative. SQLite is a rebuildable cache and history log; deleting it must never break CLI workflows.
- **No secrets persisted or leaked**: SQLite, observer snapshots, operation records, generated OpenTofu workspaces, and `sites` catalog output must never store or emit API tokens, AWS/SMTP credentials, `.env` contents, Compose `environment` values, or OpenTofu plan contents.
- **Read-only control-plane boundaries**: `sites`, `observe`, and `daemon` are strictly read-only. They inspect local/provider state and plan guarded operations without running Docker or provider mutations.
- **Explicit, guarded mutations**: mutation commands remain explicit, convergent, and operator-invoked (with `--dry-run` / `--json`). OpenTofu `infra apply` runs only in the foreground against an explicit saved plan file with confirmation (`--yes` or interactive prompt); destroy, import, and background workers are out of scope.
- **TUI boundary**: the TUI consumes existing JSON CLI surfaces rather than reaching into lower-level internals directly, keeping CLI and TUI behavior aligned.
- **Avoid premature layering**: keep the codebase module-oriented; introduce new abstractions only when they eliminate concrete duplication or drift.

## Non-Goals

`homesrvctl` intentionally does not try to be a general-purpose IaC framework, a generic app/framework generator, a replacement for Docker Compose / Traefik / `cloudflared`, or a full Cloudflare/mail administration console.

## Public Contracts

Do not drift casually on:

- CLI command names and major flags
- JSON output shapes (all carry top-level `schema_version`)
- `~/.config/homesrvctl/config.yml` and `~/.config/homesrvctl/sites.yaml` schemas
- Stack-local `<stack>/homesrvctl.yml` schema
- Documented scaffold output layouts
