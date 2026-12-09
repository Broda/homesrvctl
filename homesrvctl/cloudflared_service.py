from __future__ import annotations

from dataclasses import dataclass
import getpass
import grp
import json
import os
from pathlib import Path
import pwd
import shlex
import shutil
import stat

import typer
import yaml

from homesrvctl.cloudflared import CloudflaredConfigError, cloudflared_credentials_path
from homesrvctl.shell import run_command

SHARED_GROUP_NAME = "homesrvctl"
SHARED_CONFIG_DIR = Path("/srv/homesrvctl/cloudflared")
SHARED_CONFIG_PATH = SHARED_CONFIG_DIR / "config.yml"
SHARED_COMPOSE_PATH = SHARED_CONFIG_DIR / "compose.yml"
CLOUDFLARED_DOCKER_IMAGE = "cloudflare/cloudflared:2026.10.4"
SYSTEMD_OVERRIDE_PATH = "/etc/systemd/system/cloudflared.service.d/override.conf"
SYSTEMD_UNIT_PATH = "/etc/systemd/system/cloudflared.service"
SUDOERS_PATH = "/etc/sudoers.d/homesrvctl-cloudflared"


@dataclass(slots=True)
class CloudflaredDockerContainer:
    name: str
    config_path: str | None
    compose_file: str | None
    compose_service: str | None
    working_dir: str | None
    uses_token_file: bool = False


@dataclass(slots=True)
class CloudflaredRuntime:
    mode: str
    active: bool
    detail: str
    restart_command: list[str] | None = None
    reload_command: list[str] | None = None
    logs_command: list[str] | None = None
    container_name: str | None = None
    compose_file: str | None = None
    compose_service: str | None = None
    config_path: str | None = None


@dataclass(slots=True)
class CloudflaredSystemdUnit:
    present: bool
    exec_start: str | None
    config_path: str | None
    user: str | None
    group: str | None


@dataclass(slots=True)
class CloudflaredSetupReport:
    ok: bool
    setup_state: str
    mode: str
    systemd_managed: bool
    active: bool
    configured_path: str
    configured_exists: bool
    configured_writable: bool
    configured_credentials_path: str | None
    configured_credentials_exists: bool | None
    configured_credentials_readable: bool | None
    configured_credentials_group_readable: bool | None
    configured_credentials_owner: str | None
    configured_credentials_group: str | None
    configured_credentials_mode: str | None
    runtime_path: str | None
    runtime_exists: bool | None
    runtime_readable: bool | None
    paths_aligned: bool | None
    ingress_mutation_available: bool
    account_inspection_available: bool
    service_user: str | None
    service_group: str | None
    shared_group: str
    current_user: str
    current_user_in_shared_group: bool
    current_user_in_docker_group: bool
    service_control_available: bool
    service_control_command: list[str] | None
    sudoers_path: str
    detail: str
    issues: list[str]
    next_commands: list[str]
    override_path: str | None = None
    override_content: str | None = None
    notes: list[str] | None = None


class CloudflaredServiceError(RuntimeError):
    pass


def detect_cloudflared_runtime(*, config_path: Path | None = None, quiet: bool = False) -> CloudflaredRuntime:
    docker_ps = run_command(
        ["docker", "ps", "--filter", "name=cloudflared", "--filter", "status=running", "--format", "{{.Names}}"],
        quiet=quiet,
    )
    container_names = [line.strip() for line in docker_ps.stdout.splitlines() if line.strip()] if docker_ps.ok else []
    if container_names:
        selected_name, docker_info = _select_docker_cloudflared_container(
            container_names,
            config_path=config_path,
            quiet=quiet,
        )
        if docker_info and docker_info.compose_file and docker_info.compose_service:
            detail = f"docker compose service {docker_info.compose_service} ({selected_name}) is running"
            restart_command = [
                "docker",
                "compose",
                "-f",
                docker_info.compose_file,
                "restart",
                docker_info.compose_service,
            ]
        else:
            detail = f"running container(s): {', '.join(container_names)}"
            restart_command = ["docker", "restart", selected_name]
        return CloudflaredRuntime(
            mode="docker",
            active=True,
            detail=detail,
            restart_command=restart_command,
            reload_command=None,
            logs_command=["docker", "logs", "--tail", "100", selected_name],
            container_name=selected_name,
            compose_file=docker_info.compose_file if docker_info else None,
            compose_service=docker_info.compose_service if docker_info else None,
            config_path=docker_info.config_path if docker_info else None,
        )

    systemctl = run_command(["systemctl", "is-active", "cloudflared"], quiet=quiet)
    if systemctl.ok and systemctl.stdout == "active":
        can_reload = run_command(
            ["systemctl", "show", "cloudflared", "--property", "CanReload", "--value"],
            quiet=quiet,
        )
        reload_command = ["systemctl", "reload", "cloudflared"] if can_reload.ok and can_reload.stdout.lower() == "yes" else None
        return CloudflaredRuntime(
            mode="systemd",
            active=True,
            detail="systemd service is active",
            restart_command=["systemctl", "restart", "cloudflared"],
            reload_command=reload_command,
            logs_command=["journalctl", "-u", "cloudflared", "-n", "100", "--no-pager"],
        )

    pgrep = run_command(["pgrep", "-fa", "cloudflared"], quiet=quiet)
    if pgrep.ok and pgrep.stdout.strip():
        return CloudflaredRuntime(
            mode="process",
            active=True,
            detail=f"process present: {pgrep.stdout}",
            restart_command=None,
            reload_command=None,
            logs_command=None,
        )

    detail = systemctl.stderr or systemctl.stdout or "cloudflared not detected via docker, systemd, or process scan"
    return CloudflaredRuntime(mode="absent", active=False, detail=detail, restart_command=None, reload_command=None, logs_command=None)


def inspect_cloudflared_docker_container(container_name: str, *, quiet: bool = False) -> CloudflaredDockerContainer | None:
    result = run_command(["docker", "inspect", container_name], quiet=quiet)
    if not result.ok or not result.stdout.strip():
        return None
    try:
        parsed = json.loads(result.stdout)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, list) or not parsed or not isinstance(parsed[0], dict):
        return None
    entry = parsed[0]
    mounts = entry.get("Mounts") if isinstance(entry.get("Mounts"), list) else []
    config_block = entry.get("Config") if isinstance(entry.get("Config"), dict) else {}
    labels = config_block.get("Labels") if isinstance(config_block.get("Labels"), dict) else {}
    cmd_parts: list[str] = []
    for key in ("Cmd",):
        raw = config_block.get(key)
        if isinstance(raw, list):
            cmd_parts.extend(str(item) for item in raw)
    if not cmd_parts and isinstance(entry.get("Args"), list):
        cmd_parts.extend(str(item) for item in entry["Args"])

    container_config_arg = _config_path_from_argv(cmd_parts)
    uses_token_file = "--token-file" in cmd_parts
    host_config_path = _resolve_docker_host_config_path(container_config_arg, mounts)

    raw_compose_files = str(labels.get("com.docker.compose.project.config_files") or "").strip()
    compose_file = raw_compose_files.split(",", 1)[0].strip() if raw_compose_files else None
    compose_service = str(labels.get("com.docker.compose.service") or "").strip() or None
    working_dir = str(labels.get("com.docker.compose.project.working_dir") or "").strip() or None

    return CloudflaredDockerContainer(
        name=container_name,
        config_path=host_config_path,
        compose_file=compose_file,
        compose_service=compose_service,
        working_dir=working_dir,
        uses_token_file=uses_token_file,
    )


def _select_docker_cloudflared_container(
    container_names: list[str],
    *,
    config_path: Path | None,
    quiet: bool,
) -> tuple[str, CloudflaredDockerContainer | None]:
    inspected: list[tuple[str, CloudflaredDockerContainer | None]] = []
    for name in container_names:
        info = inspect_cloudflared_docker_container(name, quiet=quiet)
        inspected.append((name, info))
        if config_path is not None and info is not None and info.config_path:
            if _same_path(config_path, Path(info.config_path)):
                return name, info
    for name, info in inspected:
        if info is not None and info.compose_file:
            return name, info
    return inspected[0]


def inspect_cloudflared_setup(config_path: Path, *, runtime: CloudflaredRuntime | None = None, quiet: bool = False) -> CloudflaredSetupReport:
    resolved_runtime = runtime or detect_cloudflared_runtime(config_path=config_path, quiet=quiet)
    is_docker_runtime = resolved_runtime.mode == "docker"
    unit = (
        CloudflaredSystemdUnit(present=False, exec_start=None, config_path=None, user=None, group=None)
        if is_docker_runtime
        else inspect_cloudflared_systemd_unit(quiet=quiet)
    )
    docker_info: CloudflaredDockerContainer | None = None
    if is_docker_runtime:
        docker_config_path = getattr(resolved_runtime, "config_path", None)
        docker_compose_file = getattr(resolved_runtime, "compose_file", None)
        docker_compose_service = getattr(resolved_runtime, "compose_service", None)
        docker_container_name = getattr(resolved_runtime, "container_name", None)
        if docker_config_path is None and docker_container_name:
            docker_info = inspect_cloudflared_docker_container(docker_container_name, quiet=quiet)
        elif docker_container_name or docker_config_path or docker_compose_file:
            docker_info = CloudflaredDockerContainer(
                name=docker_container_name or "cloudflared",
                config_path=docker_config_path,
                compose_file=docker_compose_file,
                compose_service=docker_compose_service,
                working_dir=str(Path(docker_compose_file).parent) if docker_compose_file else None,
            )

    configured_exists = _path_exists(config_path)
    configured_writable = _path_is_writable(config_path)
    if is_docker_runtime:
        runtime_path = docker_info.config_path if docker_info else None
    else:
        runtime_path = unit.config_path if unit.present else None
    runtime_exists = _path_exists(Path(runtime_path)) if runtime_path else None
    runtime_readable = _path_is_readable(Path(runtime_path)) if runtime_path else None
    paths_aligned = _same_path(config_path, Path(runtime_path)) if runtime_path else None

    issues: list[str] = []
    notes: list[str] = []
    next_commands: list[str] = []
    override_path = SYSTEMD_OVERRIDE_PATH if unit.present else None
    current_user = getpass.getuser()
    configured_credentials_path: str | None = None
    configured_credentials_exists: bool | None = None
    configured_credentials_readable: bool | None = None
    configured_credentials_group_readable: bool | None = None
    configured_credentials_owner: str | None = None
    configured_credentials_group: str | None = None
    configured_credentials_mode: str | None = None
    target_config_path = SHARED_CONFIG_PATH if unit.present else config_path
    target_credentials_path: Path | None = None
    override_content = render_cloudflared_systemd_override(target_config_path) if unit.present else None
    current_user_groups = _current_user_groups()
    current_user_in_shared_group = SHARED_GROUP_NAME in current_user_groups
    current_user_in_docker_group = "docker" in current_user_groups
    if is_docker_runtime:
        service_control_command = resolved_runtime.restart_command
        service_control_available = os.geteuid() == 0 or current_user_in_docker_group
    else:
        service_control_command = _service_control_command(["systemctl", "restart", "cloudflared"])
        service_control_available = _service_control_available()

    if not configured_exists:
        issues.append(f"configured cloudflared config is missing: {config_path}")
    if not configured_writable:
        issues.append(f"configured cloudflared config is not writable by the current user: {config_path}")
    if os.geteuid() != 0 and not current_user_in_shared_group and (not is_docker_runtime or not configured_writable):
        issues.append(f"current user is not in the {SHARED_GROUP_NAME} group")
    if is_docker_runtime:
        if runtime_path and not paths_aligned:
            issues.append(
                f"Docker cloudflared container uses {runtime_path}, but homesrvctl is configured for {config_path}"
            )
        if runtime_path and runtime_exists is False:
            issues.append(f"Docker cloudflared config path is missing: {runtime_path}")
        if runtime_path and runtime_exists and runtime_readable is False:
            issues.append(f"Docker cloudflared config path is not readable by the current user: {runtime_path}")
        if os.geteuid() != 0 and not service_control_available:
            issues.append(
                "Docker service control is not available to the current user; add the operator user to the docker group"
            )
            next_commands.append(f"sudo usermod -aG docker {current_user}")
        if docker_info and docker_info.compose_file:
            notes.append(f"Docker Compose file: {docker_info.compose_file}")
    else:
        if unit.present and runtime_path and not paths_aligned:
            issues.append(
                f"systemd cloudflared service uses {runtime_path}, but homesrvctl is configured for {config_path}"
            )
        if unit.present and runtime_path and runtime_exists is False:
            issues.append(f"systemd cloudflared config path is missing: {runtime_path}")
        if unit.present and runtime_path and runtime_exists and runtime_readable is False:
            issues.append(f"systemd cloudflared config path is not readable by the current user: {runtime_path}")

    try:
        credentials_path = cloudflared_credentials_path(config_path)
    except (CloudflaredConfigError, typer.BadParameter) as exc:
        credentials_path = None
        if configured_exists:
            issues.append(str(exc))
    except Exception as exc:  # pragma: no cover - defensive
        credentials_path = None
        if configured_exists:
            issues.append(str(exc))
    else:
        configured_credentials_path = str(credentials_path)
        configured_credentials_exists = _path_exists(credentials_path)
        if configured_credentials_exists:
            configured_credentials_readable = _path_is_readable(credentials_path)
            metadata = _path_metadata(credentials_path)
            configured_credentials_group_readable = metadata["group_readable"]
            configured_credentials_owner = metadata["owner"]
            configured_credentials_group = metadata["group"]
            configured_credentials_mode = metadata["mode"]
            if configured_credentials_readable:
                target_credentials_path = credentials_path
            else:
                notes.append(
                    "account inspection unavailable: cloudflared credentials are not readable by the current user"
                )
                target_credentials_path = SHARED_CONFIG_DIR / credentials_path.name
        else:
            issues.append(f"cloudflared credentials file missing: {credentials_path}")
            target_credentials_path = SHARED_CONFIG_DIR / credentials_path.name

    if resolved_runtime.mode == "process":
        notes.append(
            "process runtime detected; automatic setup repair is only modeled for Docker Compose and systemd runtimes"
        )
    if unit.present and os.geteuid() != 0 and not service_control_available:
        issues.append(
            "cloudflared service restart/reload is not available to the current user; run `sudo homesrvctl bootstrap wiring --runtime systemd`"
        )
    if not is_docker_runtime and os.geteuid() != 0 and not current_user_in_docker_group:
        notes.append("current user is not in the docker group; stack lifecycle commands may fail")
    if resolved_runtime.mode == "absent" and not unit.present:
        notes.append("cloudflared runtime not detected; setup guidance is based on the configured path only")

    ingress_mutation_available = configured_exists and configured_writable and (paths_aligned is not False)
    account_inspection_available = bool(configured_credentials_exists and configured_credentials_readable)

    if (unit.present or is_docker_runtime) and paths_aligned is False:
        setup_state = "misaligned"
    elif issues:
        setup_state = "repair needed"
    elif account_inspection_available:
        setup_state = "ready"
    else:
        setup_state = "partial"

    if is_docker_runtime and setup_state in {"misaligned", "repair needed"}:
        if docker_info and docker_info.compose_file:
            next_commands.append(f"docker compose -f {shlex.quote(docker_info.compose_file)} up -d --force-recreate")
        else:
            next_commands.append("homesrvctl bootstrap wiring --runtime docker")
    elif unit.present and setup_state in {"misaligned", "repair needed", "partial"}:
        next_commands.extend(
            _systemd_setup_commands(
                current_user=current_user,
                configured_path=config_path,
                runtime_path=Path(runtime_path) if runtime_path else None,
                runtime_exists=runtime_exists is True,
                configured_credentials_path=Path(configured_credentials_path) if configured_credentials_path else None,
                target_config_path=target_config_path,
                target_credentials_path=target_credentials_path,
                override_path=override_path,
                override_content=override_content,
            )
        )

    if setup_state == "ready":
        if is_docker_runtime and docker_info and docker_info.compose_file:
            detail = f"Docker Compose cloudflared setup is ready: {config_path} ({docker_info.compose_file})"
        elif is_docker_runtime:
            detail = f"Docker cloudflared setup is ready: {config_path}"
        else:
            detail = f"shared-group cloudflared setup is ready: {config_path}"
    elif setup_state == "partial":
        detail = "ingress mutations are ready, but account inspection is unavailable from the current user"
    else:
        detail = issues[0]

    return CloudflaredSetupReport(
        ok=setup_state in {"ready", "partial"},
        setup_state=setup_state,
        mode=resolved_runtime.mode,
        systemd_managed=unit.present,
        active=resolved_runtime.active,
        configured_path=str(config_path),
        configured_exists=configured_exists,
        configured_writable=configured_writable,
        configured_credentials_path=configured_credentials_path,
        configured_credentials_exists=configured_credentials_exists,
        configured_credentials_readable=configured_credentials_readable,
        configured_credentials_group_readable=configured_credentials_group_readable,
        configured_credentials_owner=configured_credentials_owner,
        configured_credentials_group=configured_credentials_group,
        configured_credentials_mode=configured_credentials_mode,
        runtime_path=runtime_path,
        runtime_exists=runtime_exists,
        runtime_readable=runtime_readable,
        paths_aligned=paths_aligned,
        ingress_mutation_available=ingress_mutation_available,
        account_inspection_available=account_inspection_available,
        service_user=unit.user,
        service_group=unit.group,
        shared_group=SHARED_GROUP_NAME,
        current_user=current_user,
        current_user_in_shared_group=current_user_in_shared_group,
        current_user_in_docker_group=current_user_in_docker_group,
        service_control_available=service_control_available,
        service_control_command=service_control_command,
        sudoers_path=SUDOERS_PATH,
        detail=detail,
        issues=issues,
        next_commands=next_commands,
        override_path=override_path,
        override_content=override_content,
        notes=notes,
    )


def inspect_cloudflared_systemd_unit(*, quiet: bool = False) -> CloudflaredSystemdUnit:
    result = run_command(
        ["systemctl", "show", "cloudflared", "--property", "ExecStart", "--property", "User", "--property", "Group"],
        quiet=quiet,
    )
    if not result.ok:
        return CloudflaredSystemdUnit(present=False, exec_start=None, config_path=None, user=None, group=None)

    lines = {}
    for line in result.stdout.splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        lines[key.strip()] = value.strip()

    exec_start = lines.get("ExecStart")
    if not exec_start:
        return CloudflaredSystemdUnit(present=False, exec_start=None, config_path=None, user=None, group=None)

    return CloudflaredSystemdUnit(
        present=True,
        exec_start=exec_start,
        config_path=_config_path_from_exec_start(exec_start),
        user=lines.get("User") or None,
        group=lines.get("Group") or None,
    )


def restart_cloudflared_service() -> CloudflaredRuntime:
    runtime = detect_cloudflared_runtime()
    if not runtime.active:
        raise CloudflaredServiceError(runtime.detail)
    if runtime.restart_command is None:
        raise CloudflaredServiceError(f"{runtime.detail}; restart cloudflared manually")

    command = _service_control_command(runtime.restart_command)
    if command is None:
        raise CloudflaredServiceError(
            f"{runtime.detail}; restart cloudflared manually or run `sudo homesrvctl bootstrap wiring`"
        )

    result = run_command(command)
    if not result.ok:
        detail = result.stderr or result.stdout or "command failed"
        raise CloudflaredServiceError(f"{runtime.mode} restart failed: {detail}")
    return runtime


def reload_cloudflared_service() -> CloudflaredRuntime:
    runtime = detect_cloudflared_runtime()
    if not runtime.active:
        raise CloudflaredServiceError(runtime.detail)
    if runtime.reload_command is None:
        raise CloudflaredServiceError(f"{runtime.detail}; reload is not supported for this runtime")

    command = _service_control_command(runtime.reload_command)
    if command is None:
        raise CloudflaredServiceError(
            f"{runtime.detail}; reload cloudflared manually or run `sudo homesrvctl bootstrap wiring`"
        )

    result = run_command(command)
    if not result.ok:
        detail = result.stderr or result.stdout or "command failed"
        raise CloudflaredServiceError(f"{runtime.mode} reload failed: {detail}")
    return runtime


def _config_path_from_exec_start(exec_start: str) -> str | None:
    marker = "argv[]="
    if marker not in exec_start:
        return None
    argv = exec_start.split(marker, 1)[1].split(" ;", 1)[0].strip()
    return _config_path_from_argv(shlex.split(argv))


def _config_path_from_argv(parts: list[str]) -> str | None:
    for index, part in enumerate(parts):
        if part == "--config" and index + 1 < len(parts):
            return parts[index + 1]
        if part.startswith("--config="):
            return part.split("=", 1)[1]
    return None


def _resolve_docker_host_config_path(container_config_path: str | None, mounts: list[object]) -> str | None:
    bind_mounts: list[tuple[Path, Path]] = []
    for mount in mounts:
        if not isinstance(mount, dict) or mount.get("Type") != "bind":
            continue
        source = mount.get("Source")
        destination = mount.get("Destination")
        if source and destination:
            bind_mounts.append((Path(str(source)), Path(str(destination))))

    if container_config_path:
        target = Path(container_config_path)
        for source, destination in bind_mounts:
            if destination == target:
                return str(source)
        for source, destination in bind_mounts:
            try:
                rel = target.relative_to(destination)
            except ValueError:
                continue
            return str(source / rel)
        return container_config_path

    for source, _ in bind_mounts:
        if source.name in {"config.yml", "config.yaml"}:
            return str(source)
    return None


def _same_path(left: Path, right: Path) -> bool:
    try:
        return left.resolve(strict=False) == right.resolve(strict=False)
    except OSError:
        return str(left) == str(right)


def render_cloudflared_compose(
    config_path: Path,
    credentials_path: Path,
    *,
    image: str = CLOUDFLARED_DOCKER_IMAGE,
    container_name: str = "cloudflared-production",
    token_file: Path | None = None,
) -> str:
    config_dir = config_path.parent
    try:
        rel_config = f"./{config_path.relative_to(config_dir)}"
    except ValueError:
        rel_config = str(config_path)
    try:
        rel_credentials = f"./{credentials_path.relative_to(config_dir)}"
    except ValueError:
        rel_credentials = str(credentials_path)

    command_lines = [
        "      - --no-autoupdate",
        "      - --metrics",
        "      - 127.0.0.1:20241",
        "      - --config",
        f"      - {config_path}",
        "      - tunnel",
        "      - run",
    ]
    volume_lines = [
        f"      - {rel_config}:{config_path}:ro",
        f"      - {rel_credentials}:{credentials_path}:ro",
    ]
    if token_file is not None:
        try:
            rel_token = f"./{token_file.relative_to(config_dir)}"
        except ValueError:
            rel_token = str(token_file)
        command_lines.extend(["      - --token-file", "      - /run/secrets/tunnel-token"])
        volume_lines.append(f"      - {rel_token}:/run/secrets/tunnel-token:ro")

    return "\n".join(
        [
            "services:",
            "  cloudflared:",
            f"    image: {image}",
            f"    container_name: {container_name}",
            "    restart: unless-stopped",
            "    network_mode: host",
            "    command:",
            *command_lines,
            "    volumes:",
            *volume_lines,
            "",
        ]
    )


def _path_is_readable(path: Path) -> bool:
    try:
        path.read_text(encoding="utf-8")
    except OSError:
        return False
    return True


def _path_exists(path: Path) -> bool:
    try:
        return path.exists()
    except OSError:
        return False


def _path_is_writable(path: Path) -> bool:
    if _path_exists(path):
        return os.access(path, os.W_OK)
    target = path.parent
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError:
        return False
    return target.exists() and os.access(target, os.W_OK)


def _current_user_groups() -> set[str]:
    user = getpass.getuser()
    groups: set[str] = set()
    try:
        primary_gid = pwd.getpwnam(user).pw_gid
        groups.add(grp.getgrgid(primary_gid).gr_name)
    except KeyError:
        pass
    for group in grp.getgrall():
        if user in group.gr_mem:
            groups.add(group.gr_name)
    return groups


def _service_control_command(command: list[str] | None) -> list[str] | None:
    if command is None:
        return None
    if os.geteuid() == 0:
        return command
    if command[:2] != ["systemctl", "restart"] and command[:2] != ["systemctl", "reload"]:
        return command
    if len(command) != 3 or command[2] != "cloudflared":
        return command
    sudo = shutil.which("sudo")
    if sudo is None:
        return None
    return [sudo, "-n", *command]


def service_control_command(command: list[str] | None) -> list[str] | None:
    return _service_control_command(command)


def _service_control_available() -> bool:
    if os.geteuid() == 0:
        return True
    return shutil.which("sudo") is not None and _path_exists(Path(SUDOERS_PATH))


def _systemd_override_content(config_path: Path) -> str:
    return render_cloudflared_systemd_override(config_path)


def render_cloudflared_systemd_override(config_path: Path) -> str:
    return "\n".join(
        [
            "[Service]",
            f"Group={SHARED_GROUP_NAME}",
            "ExecStart=",
            f"ExecStart=/usr/bin/cloudflared --no-autoupdate --config {config_path} tunnel run",
        ]
    )


def render_cloudflared_systemd_unit(config_path: Path) -> str:
    return "\n".join(
        [
            "[Unit]",
            "Description=cloudflared tunnel",
            "After=network-online.target",
            "Wants=network-online.target",
            "",
            "[Service]",
            "Type=simple",
            "User=root",
            f"Group={SHARED_GROUP_NAME}",
            f"ExecStart=/usr/bin/cloudflared --no-autoupdate --config {config_path} tunnel run",
            "Restart=on-failure",
            "RestartSec=5s",
            "",
            "[Install]",
            "WantedBy=multi-user.target",
        ]
    )


def _systemd_setup_commands(
    *,
    current_user: str,
    configured_path: Path,
    runtime_path: Path | None,
    runtime_exists: bool,
    configured_credentials_path: Path | None,
    target_config_path: Path,
    target_credentials_path: Path | None,
    override_path: str | None,
    override_content: str | None,
) -> list[str]:
    commands = [
        f"sudo groupadd -f {SHARED_GROUP_NAME}",
        f"sudo usermod -aG {SHARED_GROUP_NAME} {current_user}",
        f"sudo install -d -o root -g {SHARED_GROUP_NAME} -m 2770 {shlex.quote(str(SHARED_CONFIG_DIR))}",
    ]
    source_config_path = configured_path if _path_exists(configured_path) else runtime_path
    if source_config_path is not None and not _path_exists(source_config_path):
        source_config_path = runtime_path if runtime_path is not None and _path_exists(runtime_path) else None
    rendered_config = _render_target_config_content(source_config_path, target_credentials_path)
    if rendered_config is not None:
        commands.append(
            f"sudo tee {shlex.quote(str(target_config_path))} >/dev/null <<'EOF'\n{rendered_config}\nEOF"
        )
        commands.append(f"sudo chown root:{SHARED_GROUP_NAME} {shlex.quote(str(target_config_path))}")
        commands.append(f"sudo chmod 660 {shlex.quote(str(target_config_path))}")
    elif runtime_path and runtime_exists:
        commands.append(
            f"sudo install -o root -g {SHARED_GROUP_NAME} -m 660 {shlex.quote(str(runtime_path))} {shlex.quote(str(target_config_path))}"
        )
    else:
        commands.append(f"sudoedit {shlex.quote(str(target_config_path))}")

    if configured_credentials_path and _path_exists(configured_credentials_path) and target_credentials_path is not None:
        commands.append(
            f"sudo install -o root -g {SHARED_GROUP_NAME} -m 640 {shlex.quote(str(configured_credentials_path))} {shlex.quote(str(target_credentials_path))}"
        )
    elif target_credentials_path is not None:
        commands.append(f"sudoedit {shlex.quote(str(target_credentials_path))}")

    if override_path and override_content:
        commands.extend(
            [
                "sudo install -d -m 755 /etc/systemd/system/cloudflared.service.d",
                f"sudo tee {override_path} >/dev/null <<'EOF'\n{override_content}\nEOF",
                f"sudo tee {SUDOERS_PATH} >/dev/null <<'EOF'\n{render_cloudflared_sudoers()}\nEOF",
                f"sudo chmod 440 {SUDOERS_PATH}",
                f"sudo visudo -cf {SUDOERS_PATH}",
                "sudo systemctl daemon-reload",
                "sudo systemctl restart cloudflared",
            ]
        )
    return commands


def render_cloudflared_sudoers(systemctl_path: str | None = None) -> str:
    resolved_systemctl = systemctl_path or shutil.which("systemctl") or "/usr/bin/systemctl"
    return "\n".join(
        [
            "# Managed by homesrvctl.",
            f"%{SHARED_GROUP_NAME} ALL=(root) NOPASSWD: "
            f"{resolved_systemctl} restart cloudflared, {resolved_systemctl} reload cloudflared",
            "",
        ]
    )


def _render_target_config_content(config_path: Path | None, target_credentials_path: Path | None) -> str | None:
    return render_cloudflared_target_config_content(config_path, target_credentials_path)


def render_cloudflared_target_config_content(config_path: Path | None, target_credentials_path: Path | None) -> str | None:
    if config_path is None or not _path_exists(config_path):
        return None
    try:
        parsed = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return None
    if not isinstance(parsed, dict):
        return None
    if target_credentials_path is not None:
        parsed["credentials-file"] = str(target_credentials_path)
    return yaml.safe_dump(parsed, sort_keys=False).rstrip()


def _path_metadata(path: Path) -> dict[str, object]:
    try:
        stat_result = path.stat()
    except OSError:
        return {
            "owner": None,
            "group": None,
            "mode": None,
            "group_readable": None,
        }
    mode = stat.S_IMODE(stat_result.st_mode)
    try:
        owner = pwd.getpwuid(stat_result.st_uid).pw_name
    except KeyError:
        owner = str(stat_result.st_uid)
    try:
        group = grp.getgrgid(stat_result.st_gid).gr_name
    except KeyError:
        group = str(stat_result.st_gid)
    return {
        "owner": owner,
        "group": group,
        "mode": format(mode, "03o"),
        "group_readable": bool(mode & stat.S_IRGRP),
    }
