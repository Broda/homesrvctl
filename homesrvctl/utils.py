from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable

import typer


HOSTNAME_RE = re.compile(
    r"^(?=.{1,253}$)(?!-)(?:[a-zA-Z0-9-]{1,63}\.)+[A-Za-z]{2,63}$"
)

DOMAIN_RE = re.compile(
    r"^(?=.{1,253}$)(?!-)(?:[a-zA-Z0-9-]{1,63}\.)+[A-Za-z]{2,63}$"
)

STACK_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
INTERNAL_HOSTNAME_SUFFIXES: tuple[str, ...] = (
    ".internal",
    ".local",
    ".localhost",
    ".lan",
    ".home.arpa",
    ".ts.net",
)
INTERNAL_EXPOSURE_VALUES: frozenset[str] = frozenset({"internal", "private", "local", "tailscale"})

COMMON_SECOND_LEVEL_SUFFIXES = {"co", "com", "net", "org", "gov", "ac"}
JSON_SCHEMA_VERSION = "1"


def info(message: str) -> None:
    typer.secho(message, fg=typer.colors.CYAN)


def success(message: str) -> None:
    typer.secho(message, fg=typer.colors.GREEN)


def warn(message: str) -> None:
    typer.secho(message, fg=typer.colors.YELLOW)


def error(message: str) -> None:
    typer.secho(message, fg=typer.colors.RED, err=True)


def bullet_report(symbol: str, label: str, detail: str, ok: bool) -> None:
    color = typer.colors.GREEN if ok else typer.colors.RED
    typer.secho(f"{symbol} {label}: {detail}", fg=color)


def hostname_to_safe_name(hostname: str) -> str:
    safe = re.sub(r"[^a-zA-Z0-9]+", "-", hostname.strip().lower())
    safe = safe.strip("-")
    return safe or "host"


def validate_hostname(hostname: str) -> str:
    candidate = hostname.strip().lower()
    if "/" in candidate or "://" in candidate or "*" in candidate:
        raise typer.BadParameter("hostname must be a plain hostname without scheme, path, or wildcard")
    if not HOSTNAME_RE.match(candidate):
        raise typer.BadParameter(f"invalid hostname: {hostname}")
    return candidate


def validate_stack_name(target: str) -> str:
    candidate = target.strip()
    if not candidate or "/" in candidate or "://" in candidate or "*" in candidate or candidate in {".", ".."}:
        raise typer.BadParameter(f"invalid stack name or hostname: {target}")
    if "." in candidate:
        return validate_hostname(candidate)
    if not STACK_NAME_RE.fullmatch(candidate):
        raise typer.BadParameter(f"invalid stack name or hostname: {target}")
    return candidate


def is_internal_hostname(hostname: str) -> bool:
    candidate = hostname.strip().lower().rstrip(".")
    if not candidate or "." not in candidate:
        return True
    return any(candidate.endswith(suffix) for suffix in INTERNAL_HOSTNAME_SUFFIXES)


def is_internal_stack(
    target: str,
    *,
    local_config: dict[str, object] | None = None,
    deployment_kind: str = "site",
) -> bool:
    if isinstance(local_config, dict):
        exposure = str(local_config.get("exposure") or "").strip().lower()
        if exposure in INTERNAL_EXPOSURE_VALUES:
            return True
        if exposure == "public":
            return False
        if "public" in local_config and isinstance(local_config["public"], bool):
            return not local_config["public"]
    if is_internal_hostname(target):
        return True
    return deployment_kind == "app" and "." not in target


def validate_bare_domain(domain: str) -> str:
    candidate = validate_hostname(domain)
    labels = candidate.split(".")
    if len(labels) == 2:
        return candidate
    if len(labels) == 3 and labels[-2] in COMMON_SECOND_LEVEL_SUFFIXES and len(labels[-1]) == 2:
        return candidate
    raise typer.BadParameter(
        "domain must look like a bare registrable domain, not a subdomain; examples: example.com, example.co.uk"
    )


def traefik_host_rule(hostname: str) -> str:
    valid_hostname = validate_hostname(hostname)
    try:
        apex = validate_bare_domain(valid_hostname)
    except typer.BadParameter:
        return f"Host(`{valid_hostname}`)"
    return f"Host(`{apex}`) || Host(`www.{apex}`)"


def ensure_directory(path: Path, dry_run: bool = False, quiet: bool = False) -> None:
    if dry_run:
        if not quiet:
            info(f"[dry-run] mkdir -p {path}")
        return
    path.mkdir(parents=True, exist_ok=True)


def write_text_file(path: Path, content: str, force: bool, dry_run: bool = False, quiet: bool = False) -> None:
    if path.exists() and not force:
        raise typer.BadParameter(f"refusing to overwrite existing file without --force: {path}")
    if dry_run:
        if not quiet:
            info(f"[dry-run] write {path}")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def print_commands(commands: Iterable[list[str]]) -> None:
    for command in commands:
        info(f"$ {' '.join(command)}")


def with_json_schema(payload: dict[str, object]) -> dict[str, object]:
    return {"schema_version": JSON_SCHEMA_VERSION, **payload}
