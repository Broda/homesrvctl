from __future__ import annotations

import json
from pathlib import Path

from homesrvctl import cloudflared_service
from homesrvctl.cloudflared_service import CloudflaredServiceError
from homesrvctl.shell import CommandResult


def test_detect_cloudflared_runtime_falls_back_to_systemd_when_no_docker_container(monkeypatch) -> None:
    calls: list[tuple[list[str], bool]] = []

    def fake_run_command(command: list[str], cwd=None, dry_run: bool = False, quiet: bool = False):  # noqa: ANN001, ANN202
        calls.append((command, quiet))
        if command[:2] == ["docker", "ps"]:
            return CommandResult(command, 0, "", "")
        if command[:2] == ["systemctl", "is-active"]:
            return CommandResult(command, 0, "active", "")
        if command[:4] == ["systemctl", "show", "cloudflared", "--property"]:
            return CommandResult(command, 0, "yes", "")
        raise AssertionError(f"unexpected command: {command}")

    monkeypatch.setattr(cloudflared_service, "run_command", fake_run_command)

    runtime = cloudflared_service.detect_cloudflared_runtime()

    assert runtime.mode == "systemd"
    assert runtime.active
    assert runtime.restart_command == ["systemctl", "restart", "cloudflared"]
    assert runtime.reload_command == ["systemctl", "reload", "cloudflared"]
    assert calls == [
        (["docker", "ps", "--filter", "name=cloudflared", "--filter", "status=running", "--format", "{{.Names}}"], False),
        (["systemctl", "is-active", "cloudflared"], False),
        (["systemctl", "show", "cloudflared", "--property", "CanReload", "--value"], False),
    ]


def test_detect_cloudflared_runtime_honors_quiet(monkeypatch) -> None:
    quiet_flags: list[bool] = []

    def fake_run_command(command: list[str], cwd=None, dry_run: bool = False, quiet: bool = False):  # noqa: ANN001, ANN202
        quiet_flags.append(quiet)
        if command[:2] == ["docker", "ps"]:
            return CommandResult(command, 0, "", "")
        if command[:2] == ["systemctl", "is-active"]:
            return CommandResult(command, 0, "active", "")
        if command[:4] == ["systemctl", "show", "cloudflared", "--property"]:
            return CommandResult(command, 0, "yes", "")
        raise AssertionError(f"unexpected command: {command}")

    monkeypatch.setattr(cloudflared_service, "run_command", fake_run_command)

    runtime = cloudflared_service.detect_cloudflared_runtime(quiet=True)

    assert runtime.mode == "systemd"
    assert quiet_flags == [True, True, True]


def test_detect_cloudflared_runtime_prefers_docker_compose_over_systemd(monkeypatch) -> None:
    inspect_payload = json.dumps(
        [
            {
                "Mounts": [
                    {
                        "Type": "bind",
                        "Source": "/srv/homesrvctl/cloudflared/config.yml",
                        "Destination": "/srv/homesrvctl/cloudflared/config.yml",
                    }
                ],
                "Config": {
                    "Cmd": [
                        "--no-autoupdate",
                        "--config",
                        "/srv/homesrvctl/cloudflared/config.yml",
                        "tunnel",
                        "run",
                        "--token-file",
                        "/run/secrets/tunnel-token",
                    ],
                    "Labels": {
                        "com.docker.compose.project.config_files": "/srv/homesrvctl/cloudflared/compose.yml",
                        "com.docker.compose.project.working_dir": "/srv/homesrvctl/cloudflared",
                        "com.docker.compose.service": "cloudflared",
                    },
                },
            }
        ]
    )

    def fake_run_command(command: list[str], cwd=None, dry_run: bool = False, quiet: bool = False):  # noqa: ANN001, ANN202
        if command[:2] == ["docker", "ps"]:
            return CommandResult(command, 0, "cloudflared-production", "")
        if command == ["docker", "inspect", "cloudflared-production"]:
            return CommandResult(command, 0, inspect_payload, "")
        raise AssertionError(f"unexpected command: {command}")

    monkeypatch.setattr(cloudflared_service, "run_command", fake_run_command)

    runtime = cloudflared_service.detect_cloudflared_runtime()

    assert runtime.mode == "docker"
    assert runtime.active
    assert runtime.container_name == "cloudflared-production"
    assert runtime.compose_file == "/srv/homesrvctl/cloudflared/compose.yml"
    assert runtime.compose_service == "cloudflared"
    assert runtime.config_path == "/srv/homesrvctl/cloudflared/config.yml"
    assert runtime.restart_command == [
        "docker",
        "compose",
        "-f",
        "/srv/homesrvctl/cloudflared/compose.yml",
        "restart",
        "cloudflared",
    ]
    assert runtime.logs_command == ["docker", "logs", "--tail", "100", "cloudflared-production"]
    assert runtime.reload_command is None


def test_detect_cloudflared_runtime_handles_plain_docker_container(monkeypatch) -> None:
    def fake_run_command(command: list[str], cwd=None, dry_run: bool = False, quiet: bool = False):  # noqa: ANN001, ANN202
        if command[:2] == ["docker", "ps"]:
            return CommandResult(command, 0, "cloudflared\ncloudflared-sidecar", "")
        if command[:2] == ["docker", "inspect"]:
            return CommandResult(command, 0, "[]", "")
        raise AssertionError(f"unexpected command: {command}")

    monkeypatch.setattr(cloudflared_service, "run_command", fake_run_command)

    runtime = cloudflared_service.detect_cloudflared_runtime()

    assert runtime.mode == "docker"
    assert runtime.active
    assert runtime.restart_command == ["docker", "restart", "cloudflared"]
    assert runtime.reload_command is None


def test_restart_cloudflared_service_errors_for_unmanaged_process(monkeypatch) -> None:
    monkeypatch.setattr(
        cloudflared_service,
        "detect_cloudflared_runtime",
        lambda: cloudflared_service.CloudflaredRuntime(
            mode="process",
            active=True,
            detail="process present: 123 cloudflared",
            restart_command=None,
            reload_command=None,
        ),
    )

    try:
        cloudflared_service.restart_cloudflared_service()
    except CloudflaredServiceError as exc:
        assert "restart cloudflared manually" in str(exc)
    else:
        raise AssertionError("expected CloudflaredServiceError")


def test_reload_cloudflared_service_runs_reload_command(monkeypatch) -> None:
    runtime = cloudflared_service.CloudflaredRuntime(
        mode="systemd",
        active=True,
        detail="systemd service is active",
        restart_command=["systemctl", "restart", "cloudflared"],
        reload_command=["systemctl", "reload", "cloudflared"],
    )
    calls: list[list[str]] = []

    monkeypatch.setattr(cloudflared_service, "detect_cloudflared_runtime", lambda: runtime)
    monkeypatch.setattr(cloudflared_service.os, "geteuid", lambda: 0)

    def fake_run_command(command: list[str], cwd=None, dry_run: bool = False, quiet: bool = False):  # noqa: ANN001, ANN202
        calls.append(command)
        return CommandResult(command, 0, "", "")

    monkeypatch.setattr(cloudflared_service, "run_command", fake_run_command)

    returned = cloudflared_service.reload_cloudflared_service()

    assert returned is runtime
    assert calls == [["systemctl", "reload", "cloudflared"]]


def test_reload_cloudflared_service_uses_noninteractive_sudo_for_operator(monkeypatch) -> None:
    runtime = cloudflared_service.CloudflaredRuntime(
        mode="systemd",
        active=True,
        detail="systemd service is active",
        restart_command=["systemctl", "restart", "cloudflared"],
        reload_command=["systemctl", "reload", "cloudflared"],
    )
    calls: list[list[str]] = []

    monkeypatch.setattr(cloudflared_service, "detect_cloudflared_runtime", lambda: runtime)
    monkeypatch.setattr(cloudflared_service.os, "geteuid", lambda: 1000)
    monkeypatch.setattr(cloudflared_service.shutil, "which", lambda binary: "/usr/bin/sudo" if binary == "sudo" else None)

    def fake_run_command(command: list[str], cwd=None, dry_run: bool = False, quiet: bool = False):  # noqa: ANN001, ANN202
        calls.append(command)
        return CommandResult(command, 0, "", "")

    monkeypatch.setattr(cloudflared_service, "run_command", fake_run_command)

    returned = cloudflared_service.reload_cloudflared_service()

    assert returned is runtime
    assert calls == [["/usr/bin/sudo", "-n", "systemctl", "reload", "cloudflared"]]


def test_reload_cloudflared_service_errors_when_unsupported(monkeypatch) -> None:
    monkeypatch.setattr(
        cloudflared_service,
        "detect_cloudflared_runtime",
        lambda: cloudflared_service.CloudflaredRuntime(
            mode="docker",
            active=True,
            detail="running container(s): cloudflared",
            restart_command=["docker", "restart", "cloudflared"],
            reload_command=None,
        ),
    )

    try:
        cloudflared_service.reload_cloudflared_service()
    except CloudflaredServiceError as exc:
        assert "reload is not supported" in str(exc)
    else:
        raise AssertionError("expected CloudflaredServiceError")


def test_render_cloudflared_sudoers_scopes_to_restart_and_reload() -> None:
    rendered = cloudflared_service.render_cloudflared_sudoers("/usr/bin/systemctl")

    assert "%homesrvctl ALL=(root) NOPASSWD:" in rendered
    assert "/usr/bin/systemctl restart cloudflared" in rendered
    assert "/usr/bin/systemctl reload cloudflared" in rendered
    assert "docker" not in rendered


def test_inspect_cloudflared_setup_reports_partial_when_credentials_unreadable(monkeypatch, tmp_path: Path) -> None:
    config_path = tmp_path / "cloudflared" / "config.yml"
    credentials_path = tmp_path / "cloudflared" / "tunnel.json"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text("tunnel: test\ncredentials-file: tunnel.json\ningress:\n  - service: http_status:404\n", encoding="utf-8")
    credentials_path.write_text('{"AccountTag": "account-123"}', encoding="utf-8")
    monkeypatch.setattr(cloudflared_service.os, "geteuid", lambda: 0)

    monkeypatch.setattr(
        cloudflared_service,
        "inspect_cloudflared_systemd_unit",
        lambda quiet=False: cloudflared_service.CloudflaredSystemdUnit(
            present=True,
            exec_start="argv[]=/usr/bin/cloudflared --no-autoupdate --config "
            f"{config_path} tunnel run ;",
            config_path=str(config_path),
            user="root",
            group="root",
        ),
    )
    runtime = cloudflared_service.CloudflaredRuntime(mode="systemd", active=True, detail="systemd service is active")
    original_is_readable = cloudflared_service._path_is_readable
    monkeypatch.setattr(
        cloudflared_service,
        "_path_is_readable",
        lambda path: False if path == credentials_path else original_is_readable(path),
    )

    setup = cloudflared_service.inspect_cloudflared_setup(config_path, runtime=runtime)

    assert setup.ok is True
    assert setup.setup_state == "partial"
    assert setup.ingress_mutation_available is True
    assert setup.account_inspection_available is False
    assert setup.configured_credentials_path == str(credentials_path)
    assert setup.override_content is not None
    assert "Group=homesrvctl" in setup.override_content
    assert any(command == "sudo groupadd -f homesrvctl" for command in setup.next_commands)


def test_inspect_cloudflared_setup_reports_ready_when_credentials_readable(monkeypatch, tmp_path: Path) -> None:
    config_path = tmp_path / "cloudflared" / "config.yml"
    credentials_path = tmp_path / "cloudflared" / "tunnel.json"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text("tunnel: test\ncredentials-file: tunnel.json\ningress:\n  - service: http_status:404\n", encoding="utf-8")
    credentials_path.write_text('{"AccountTag": "account-123"}', encoding="utf-8")
    monkeypatch.setattr(cloudflared_service.os, "geteuid", lambda: 0)

    monkeypatch.setattr(
        cloudflared_service,
        "inspect_cloudflared_systemd_unit",
        lambda quiet=False: cloudflared_service.CloudflaredSystemdUnit(
            present=True,
            exec_start="argv[]=/usr/bin/cloudflared --no-autoupdate --config "
            f"{config_path} tunnel run ;",
            config_path=str(config_path),
            user="root",
            group="homesrvctl",
        ),
    )
    runtime = cloudflared_service.CloudflaredRuntime(mode="systemd", active=True, detail="systemd service is active")

    setup = cloudflared_service.inspect_cloudflared_setup(config_path, runtime=runtime)

    assert setup.ok is True
    assert setup.setup_state == "ready"
    assert setup.account_inspection_available is True
    assert setup.ingress_mutation_available is True
    assert setup.next_commands == []


def test_inspect_cloudflared_setup_reports_missing_operator_service_control(monkeypatch, tmp_path: Path) -> None:
    config_path = tmp_path / "cloudflared" / "config.yml"
    credentials_path = tmp_path / "cloudflared" / "tunnel.json"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text("tunnel: test\ncredentials-file: tunnel.json\ningress:\n  - service: http_status:404\n", encoding="utf-8")
    credentials_path.write_text('{"AccountTag": "account-123"}', encoding="utf-8")

    monkeypatch.setattr(cloudflared_service.os, "geteuid", lambda: 1000)
    monkeypatch.setattr(cloudflared_service, "_current_user_groups", lambda: {"homesrvctl", "docker"})
    monkeypatch.setattr(cloudflared_service, "SUDOERS_PATH", str(tmp_path / "missing-sudoers"))
    monkeypatch.setattr(cloudflared_service.shutil, "which", lambda binary: "/usr/bin/sudo" if binary == "sudo" else None)
    monkeypatch.setattr(
        cloudflared_service,
        "inspect_cloudflared_systemd_unit",
        lambda quiet=False: cloudflared_service.CloudflaredSystemdUnit(
            present=True,
            exec_start="argv[]=/usr/bin/cloudflared --no-autoupdate --config "
            f"{config_path} tunnel run ;",
            config_path=str(config_path),
            user="root",
            group="homesrvctl",
        ),
    )
    runtime = cloudflared_service.CloudflaredRuntime(mode="systemd", active=True, detail="systemd service is active")

    setup = cloudflared_service.inspect_cloudflared_setup(config_path, runtime=runtime)

    assert setup.ok is False
    assert setup.setup_state == "repair needed"
    assert setup.service_control_available is False
    assert any("service restart/reload is not available" in issue for issue in setup.issues)


def test_inspect_cloudflared_setup_handles_unreadable_runtime_path(monkeypatch, tmp_path: Path) -> None:
    config_path = tmp_path / "cloudflared" / "config.yml"
    credentials_path = tmp_path / "cloudflared" / "tunnel.json"
    runtime_path = tmp_path / "restricted" / "config.yml"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    runtime_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text("tunnel: test\ncredentials-file: tunnel.json\ningress:\n  - service: http_status:404\n", encoding="utf-8")
    credentials_path.write_text('{"AccountTag": "account-123"}', encoding="utf-8")
    runtime_path.write_text("tunnel: test\ncredentials-file: tunnel.json\n", encoding="utf-8")
    monkeypatch.setattr(cloudflared_service.os, "geteuid", lambda: 0)

    monkeypatch.setattr(
        cloudflared_service,
        "inspect_cloudflared_systemd_unit",
        lambda quiet=False: cloudflared_service.CloudflaredSystemdUnit(
            present=True,
            exec_start="argv[]=/usr/bin/cloudflared --no-autoupdate --config "
            f"{runtime_path} tunnel run ;",
            config_path=str(runtime_path),
            user="root",
            group="homesrvctl",
        ),
    )
    runtime = cloudflared_service.CloudflaredRuntime(mode="systemd", active=True, detail="systemd service is active")
    original_path_exists = cloudflared_service._path_exists
    original_is_readable = cloudflared_service._path_is_readable

    monkeypatch.setattr(
        cloudflared_service,
        "_path_exists",
        lambda path: False if path == runtime_path else original_path_exists(path),
    )
    monkeypatch.setattr(
        cloudflared_service,
        "_path_is_readable",
        lambda path: False if path == runtime_path else original_is_readable(path),
    )

    setup = cloudflared_service.inspect_cloudflared_setup(config_path, runtime=runtime)

    assert setup.ok is False
    assert setup.setup_state == "misaligned"
    assert any(f"systemd cloudflared config path is missing: {runtime_path}" == issue for issue in setup.issues)
    assert any(command == f"sudo chmod 660 {cloudflared_service.SHARED_CONFIG_PATH}" for command in setup.next_commands)


def test_inspect_cloudflared_setup_reports_ready_for_aligned_docker_compose(monkeypatch, tmp_path: Path) -> None:
    config_path = tmp_path / "cloudflared" / "config.yml"
    credentials_path = tmp_path / "cloudflared" / "tunnel.json"
    compose_path = tmp_path / "cloudflared" / "compose.yml"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text("tunnel: test\ncredentials-file: tunnel.json\ningress:\n  - service: http_status:404\n", encoding="utf-8")
    credentials_path.write_text('{"AccountTag": "account-123"}', encoding="utf-8")
    compose_path.write_text("services:\n  cloudflared: {}\n", encoding="utf-8")

    monkeypatch.setattr(cloudflared_service.os, "geteuid", lambda: 1000)
    monkeypatch.setattr(cloudflared_service, "_current_user_groups", lambda: {"homesrvctl", "docker"})
    monkeypatch.setattr(cloudflared_service, "SUDOERS_PATH", str(tmp_path / "missing-sudoers"))

    runtime = cloudflared_service.CloudflaredRuntime(
        mode="docker",
        active=True,
        detail="docker compose service cloudflared (cloudflared-production) is running",
        restart_command=["docker", "compose", "-f", str(compose_path), "restart", "cloudflared"],
        logs_command=["docker", "logs", "--tail", "100", "cloudflared-production"],
        container_name="cloudflared-production",
        compose_file=str(compose_path),
        compose_service="cloudflared",
        config_path=str(config_path),
    )

    setup = cloudflared_service.inspect_cloudflared_setup(config_path, runtime=runtime)

    assert setup.ok is True
    assert setup.setup_state == "ready"
    assert setup.mode == "docker"
    assert setup.systemd_managed is False
    assert setup.paths_aligned is True
    assert setup.service_control_available is True
    assert setup.service_control_command == ["docker", "compose", "-f", str(compose_path), "restart", "cloudflared"]
    assert setup.override_content is None
    assert setup.next_commands == []
    assert "Docker Compose cloudflared setup is ready" in setup.detail


def test_inspect_cloudflared_setup_reports_misaligned_docker_runtime(monkeypatch, tmp_path: Path) -> None:
    config_path = tmp_path / "cloudflared" / "config.yml"
    other_path = tmp_path / "other" / "config.yml"
    credentials_path = tmp_path / "cloudflared" / "tunnel.json"
    compose_path = tmp_path / "cloudflared" / "compose.yml"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    other_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text("tunnel: test\ncredentials-file: tunnel.json\ningress:\n  - service: http_status:404\n", encoding="utf-8")
    other_path.write_text("tunnel: test\n", encoding="utf-8")
    credentials_path.write_text('{"AccountTag": "account-123"}', encoding="utf-8")

    monkeypatch.setattr(cloudflared_service.os, "geteuid", lambda: 1000)
    monkeypatch.setattr(cloudflared_service, "_current_user_groups", lambda: {"homesrvctl", "docker"})

    runtime = cloudflared_service.CloudflaredRuntime(
        mode="docker",
        active=True,
        detail="docker compose service cloudflared (cloudflared-production) is running",
        restart_command=["docker", "compose", "-f", str(compose_path), "restart", "cloudflared"],
        container_name="cloudflared-production",
        compose_file=str(compose_path),
        compose_service="cloudflared",
        config_path=str(other_path),
    )

    setup = cloudflared_service.inspect_cloudflared_setup(config_path, runtime=runtime)

    assert setup.ok is False
    assert setup.setup_state == "misaligned"
    assert setup.paths_aligned is False
    assert any("Docker cloudflared container uses" in issue for issue in setup.issues)
    assert any("docker compose -f" in cmd for cmd in setup.next_commands)


def test_render_cloudflared_compose_includes_mounts_and_optional_token_file(tmp_path: Path) -> None:
    config_path = tmp_path / "config.yml"
    credentials_path = tmp_path / "tunnel.json"
    token_path = tmp_path / "tunnel.token"

    rendered = cloudflared_service.render_cloudflared_compose(
        config_path,
        credentials_path,
        token_file=token_path,
    )

    assert f"image: {cloudflared_service.CLOUDFLARED_DOCKER_IMAGE}" in rendered
    assert "network_mode: host" in rendered
    assert "      - --metrics\n      - 127.0.0.1:20241" in rendered
    assert f"./config.yml:{config_path}:ro" in rendered
    assert f"./tunnel.json:{credentials_path}:ro" in rendered
    assert "./tunnel.token:/run/secrets/tunnel-token:ro" in rendered
    assert "--token-file" in rendered
