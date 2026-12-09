from __future__ import annotations

from pathlib import Path
import pytest
import typer

import yaml

from homesrvctl.config import (
    config_sources,
    init_config,
    load_config,
    load_stack_settings,
    stack_routing_context,
    stack_config_path,
    stack_settings_sources,
)


def test_init_and_load_config(tmp_path: Path) -> None:
    config_path = tmp_path / "config.yml"
    written = init_config(config_path)

    assert written == config_path
    assert config_path.exists()

    config = load_config(config_path)
    assert config.tunnel_name == "homesrvctl-tunnel"
    assert str(config.sites_root) == "/srv/homesrvctl/sites"
    assert config.traefik_url == "http://localhost:80"
    assert str(config.cloudflared_config) == "/srv/homesrvctl/cloudflared/config.yml"
    assert config.cloudflare_api_token == ""


def test_init_config_refuses_overwrite_without_force(tmp_path: Path) -> None:
    config_path = tmp_path / "config.yml"
    init_config(config_path)

    with pytest.raises(typer.BadParameter):
        init_config(config_path)


def test_load_config_uses_cloudflare_api_token_env_fallback(monkeypatch, tmp_path: Path) -> None:
    config_path = tmp_path / "config.yml"
    init_config(config_path)
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "env-token")

    config = load_config(config_path)

    assert config.cloudflare_api_token == "env-token"


def test_load_stack_settings_uses_local_overrides(tmp_path: Path) -> None:
    config_path = tmp_path / "config.yml"
    init_config(config_path)
    config_data = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    config_data["sites_root"] = str(tmp_path / "sites")
    config_path.write_text(yaml.safe_dump(config_data, sort_keys=False), encoding="utf-8")
    config = load_config(config_path)
    stack_dir = config.hostname_dir("example.com")
    stack_dir.mkdir(parents=True)
    stack_config_path(stack_dir).write_text(
        yaml.safe_dump(
            {
                "docker_network": "edge",
                "traefik_url": "http://localhost:9000",
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )

    settings = load_stack_settings(config, "example.com")

    assert settings.has_local_config is True
    assert settings.docker_network == "edge"
    assert settings.traefik_url == "http://localhost:9000"


def test_load_stack_settings_uses_profile_before_direct_overrides(tmp_path: Path) -> None:
    config_path = tmp_path / "config.yml"
    config_path.write_text(
        yaml.safe_dump(
            {
                "sites_root": str(tmp_path / "sites"),
                "profiles": {
                    "edge": {
                        "docker_network": "edge",
                        "traefik_url": "http://localhost:9000",
                    }
                },
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    config = load_config(config_path)
    stack_dir = config.hostname_dir("example.com")
    stack_dir.mkdir(parents=True)
    stack_config_path(stack_dir).write_text(
        yaml.safe_dump({"profile": "edge", "traefik_url": "http://localhost:9001"}, sort_keys=False),
        encoding="utf-8",
    )

    settings = load_stack_settings(config, "example.com")

    assert settings.profile == "edge"
    assert settings.docker_network == "edge"
    assert settings.traefik_url == "http://localhost:9001"


def test_stack_settings_sources_reflect_stack_local_overrides(tmp_path: Path) -> None:
    config_path = tmp_path / "config.yml"
    init_config(config_path)
    config_data = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    config_data["sites_root"] = str(tmp_path / "sites")
    config_path.write_text(yaml.safe_dump(config_data, sort_keys=False), encoding="utf-8")
    config = load_config(config_path)
    stack_dir = config.hostname_dir("example.com")
    stack_dir.mkdir(parents=True)
    stack_config_path(stack_dir).write_text("traefik_url: http://localhost:9000\n", encoding="utf-8")

    settings = load_stack_settings(config, "example.com")
    sources = stack_settings_sources(config, settings)

    assert sources == {
        "docker_network": "global-default",
        "traefik_url": "stack-local",
    }


def test_stack_settings_sources_reflect_profile_inheritance(tmp_path: Path) -> None:
    config_path = tmp_path / "config.yml"
    config_path.write_text(
        yaml.safe_dump(
            {
                "sites_root": str(tmp_path / "sites"),
                "profiles": {
                    "edge": {
                        "docker_network": "edge",
                        "traefik_url": "http://localhost:9000",
                    }
                },
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    config = load_config(config_path)
    stack_dir = config.hostname_dir("example.com")
    stack_dir.mkdir(parents=True)
    stack_config_path(stack_dir).write_text("profile: edge\n", encoding="utf-8")

    settings = load_stack_settings(config, "example.com")
    sources = stack_settings_sources(config, settings)

    assert sources == {
        "docker_network": "profile:edge",
        "traefik_url": "profile:edge",
    }


def test_stack_routing_context_covers_default_profile_and_override_stacks(tmp_path: Path) -> None:
    config_path = tmp_path / "config.yml"
    config_path.write_text(
        yaml.safe_dump(
            {
                "sites_root": str(tmp_path / "sites"),
                "docker_network": "web",
                "traefik_url": "http://localhost:8081",
                "profiles": {
                    "edge": {
                        "docker_network": "edge",
                        "traefik_url": "http://localhost:9000",
                    }
                },
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    config = load_config(config_path)

    default_dir = config.hostname_dir("default.example.com")
    default_dir.mkdir(parents=True)

    profile_dir = config.hostname_dir("profile.example.com")
    profile_dir.mkdir(parents=True)
    stack_config_path(profile_dir).write_text("profile: edge\n", encoding="utf-8")

    override_dir = config.hostname_dir("override.example.com")
    override_dir.mkdir(parents=True)
    stack_config_path(override_dir).write_text(
        yaml.safe_dump({"profile": "edge", "traefik_url": "http://localhost:9001"}, sort_keys=False),
        encoding="utf-8",
    )

    default_context = stack_routing_context(config, "default.example.com")
    profile_context = stack_routing_context(config, "profile.example.com")
    override_context = stack_routing_context(config, "override.example.com")

    assert default_context["effective"] == {
        "docker_network": "web",
        "traefik_url": "http://localhost:8081",
    }
    assert default_context["effective_sources"] == {
        "docker_network": "global-config",
        "traefik_url": "global-config",
    }

    assert profile_context["profile"] == "edge"
    assert profile_context["effective"] == {
        "docker_network": "edge",
        "traefik_url": "http://localhost:9000",
    }
    assert profile_context["effective_sources"] == {
        "docker_network": "profile:edge",
        "traefik_url": "profile:edge",
    }

    assert override_context["profile"] == "edge"
    assert override_context["effective"] == {
        "docker_network": "edge",
        "traefik_url": "http://localhost:9001",
    }
    assert override_context["effective_sources"] == {
        "docker_network": "profile:edge",
        "traefik_url": "stack-local",
    }


def test_config_sources_report_empty_api_token_source(tmp_path: Path) -> None:
    config_path = tmp_path / "config.yml"
    init_config(config_path)

    config = load_config(config_path)

    assert config.cloudflare_api_token == ""
    assert config_sources(config_path)["cloudflare_api_token"] == "file-empty"


def test_config_sources_report_file_and_environment_values(monkeypatch, tmp_path: Path) -> None:
    config_path = tmp_path / "config.yml"
    config_path.write_text(
        yaml.safe_dump(
            {
                "tunnel_name": "custom-tunnel",
                "sites_root": str(tmp_path / "sites"),
                "cloudflare_api_token": "",
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "env-token")

    sources = config_sources(config_path)

    assert sources["tunnel_name"] == "file"
    assert sources["sites_root"] == "file"
    assert sources["docker_network"] == "default"
    assert sources["cloudflare_api_token"] == "environment"


def test_find_compose_file_supports_all_standard_filenames(tmp_path: Path) -> None:
    from homesrvctl.config import find_compose_file, find_compose_files

    for filename in ("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml"):
        stack_dir = tmp_path / filename.replace(".", "_")
        stack_dir.mkdir()
        compose_path = stack_dir / filename
        compose_path.write_text("services: {}\n", encoding="utf-8")
        assert find_compose_file(stack_dir) == compose_path
        assert find_compose_files(stack_dir) == [compose_path]

    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    assert find_compose_file(empty_dir) is None
    assert find_compose_files(empty_dir) == []


def test_resolve_stack_dir_and_load_stack_settings_fallback_to_apps_root(tmp_path: Path) -> None:
    from homesrvctl.config import resolve_stack_dir

    config_path = tmp_path / "config.yml"
    config_path.write_text(
        yaml.safe_dump(
            {
                "sites_root": str(tmp_path / "sites"),
                "apps_root": str(tmp_path / "apps"),
                "docker_network": "web",
                "traefik_url": "http://localhost:80",
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    config = load_config(config_path)
    app_dir = tmp_path / "apps" / "filedrop"
    app_dir.mkdir(parents=True)
    stack_config_path(app_dir).write_text("docker_network: internal\n", encoding="utf-8")

    resolved_dir, kind = resolve_stack_dir(config, "filedrop")
    assert resolved_dir == app_dir
    assert kind == "app"

    settings = load_stack_settings(config, "filedrop")
    assert settings.stack_dir == app_dir
    assert settings.has_local_config is True
    assert settings.docker_network == "internal"
