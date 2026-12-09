# Development Guide

Repository guide for `homesrvctl` (Python 3.14, `uv`, Typer CLI + Textual TUI).

## Verification

```bash
uv sync --extra dev
uv run ruff check homesrvctl tests
uv run python -m compileall -q homesrvctl tests
uv run pytest -q
uv build  # when packaging, release, or metadata changes
```

- Run lint, compile, and tests for all code changes.
- After pushing commits or tags that trigger GitHub Actions, watch the run with `gh run watch --exit-status` and inspect logs if it fails.

## Public Contracts

Treat these as stable interfaces—update tests, `README.md`, and `CHANGELOG.md` when they change:

- CLI command names and major flags
- JSON output shapes (all include top-level `schema_version`)
- `~/.config/homesrvctl/config.yml` and `~/.config/homesrvctl/sites.yaml` formats
- Stack-local `<stack>/homesrvctl.yml` format
- Documented scaffold output layouts

## Architecture & Invariants

See [`ARCHITECTURE.md`](ARCHITECTURE.md) for layer ownership. Key rules:

- **Thin commands**: `homesrvctl/commands/` orchestrates and formats output; business logic lives in `services/`, `cloudflare.py`, `cloudflared.py`, `cloudflared_service.py`, `config.py`, and `models.py`.
- **Convergent mutations**: prefer idempotent mutation commands with `--dry-run` and `--json`. Never prompt for `sudo`.
- **Rebuildable state, no secrets**: SQLite (`homesrvctl/state/`) is a rebuildable cache/history, never the source of truth, and must not store tokens, credentials, or plan contents.
- **Strict read-only surfaces**: `sites`, `observe`, and `daemon` must not mutate stacks/providers, read `.env` files, or emit Compose `environment` values.
- **Guarded OpenTofu**: `infra apply` is foreground-only and saved-plan-only (no destroy/import/background apply).
- **Narrow scaffolds**: keep templates small, deployable hosting baselines (`rust-react-postgres` is the single deliberate full-stack exception), registered in `homesrvctl/template_catalog.py`.

## Documentation

- Update `CHANGELOG.md` for user-visible changes and `README.md` for public usage changes.
- Update `ARCHITECTURE.md` only when module boundaries or invariants change, and `ROADMAP.md` when project priorities change.
- Sibling GitHub wiki updates (`../homesrvctl.wiki`) are **optional** and only needed after major feature pushes or releases (`scripts/check_wiki_sync.sh` is available as an optional check).
