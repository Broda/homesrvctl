from __future__ import annotations

import json
from pathlib import Path

import yaml
from typer.testing import CliRunner

from homesrvctl.config import load_config
from homesrvctl.main import app
from homesrvctl.services.site_catalog import (
    discover_site_catalog,
    get_site_info,
    plan_site_operation,
    validate_site_metadata,
)


def _write_config(home: Path, sites_root: Path) -> Path:
    config_dir = home / ".config" / "homesrvctl"
    config_dir.mkdir(parents=True, exist_ok=True)
    config_path = config_dir / "config.yml"
    config_path.write_text(
        yaml.safe_dump(
            {
                "tunnel_name": "homesrvctl-tunnel",
                "sites_root": str(sites_root),
                "docker_network": "web",
                "traefik_url": "http://localhost:8081",
                "cloudflared_config": "/etc/cloudflared/config.yml",
                "cloudflare_api_token": "",
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    return config_path


def _write_catalog_stack(sites_root: Path) -> Path:
    stack_dir = sites_root / "app.example.com"
    stack_dir.mkdir(parents=True)
    (stack_dir / "data").mkdir()
    (stack_dir / "data" / "app.sqlite3").write_text("", encoding="utf-8")
    (stack_dir / "docker-compose.yml").write_text(
        yaml.safe_dump(
            {
                "services": {
                    "web": {
                        "build": {
                            "context": "../source-app",
                            "dockerfile": "Dockerfile",
                        },
                        "container_name": "app-web",
                        "restart": "unless-stopped",
                        "ports": ["127.0.0.1:8080:80"],
                        "volumes": [
                            "../source-app/public:/usr/share/nginx/html:ro",
                            "web-data:/var/lib/app",
                        ],
                        "environment": [
                            "DATABASE_URL=postgres://user:password@example.invalid/app",
                            "API_SECRET=do-not-print",
                        ],
                    },
                    "postgres": {
                        "image": "postgres:16",
                        "restart": "unless-stopped",
                        "volumes": ["pg-data:/var/lib/postgresql/data"],
                    },
                },
                "volumes": {
                    "pg-data": None,
                    "web-data": None,
                },
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    return stack_dir


def _write_image_only_stack(sites_root: Path) -> Path:
    stack_dir = sites_root / "image.example.com"
    stack_dir.mkdir(parents=True)
    (stack_dir / "docker-compose.yml").write_text(
        yaml.safe_dump(
            {
                "services": {
                    "web": {
                        "image": "nginx:1.27",
                        "restart": "unless-stopped",
                    },
                    "worker": {
                        "image": "redis:7",
                        "restart": "unless-stopped",
                    },
                }
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    return stack_dir


def test_site_catalog_discovers_compose_metadata_without_env_values(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    sites_root = tmp_path / "sites"
    config_path = _write_config(home, sites_root)
    stack_dir = _write_catalog_stack(sites_root)
    config = load_config(config_path)

    result = discover_site_catalog(
        config,
        annotations_path=home / ".config" / "homesrvctl" / "missing-sites.yaml",
    )

    assert result.ok is True
    assert len(result.sites) == 1
    site = result.sites[0]
    assert site["site"] == "app.example.com"
    assert site["compose_path"] == str(stack_dir / "docker-compose.yml")
    assert site["compose_file"] == "docker-compose.yml"
    assert site["service_names"] == ["postgres", "web"]
    assert site["named_volumes"] == ["pg-data", "web-data"]
    assert site["database_hints"] == {
        "postgres_services": ["postgres"],
        "has_postgres": True,
        "sqlite_paths": [str(stack_dir / "data" / "app.sqlite3")],
        "has_sqlite": True,
    }
    web = next(service for service in site["services"] if service["name"] == "web")
    assert web["build"]["context"] == "../source-app"
    assert web["build"]["resolved_context"] == str(sites_root / "source-app")
    assert web["container_name"] == "app-web"
    assert web["restart"] == "unless-stopped"
    assert web["ports"] == [{"raw": "127.0.0.1:8080:80"}]
    assert str(sites_root / "source-app") in site["source_project_paths"]
    serialized = json.dumps(site)
    assert "do-not-print" not in serialized
    assert "password" not in serialized
    assert "API_SECRET" not in serialized


def test_site_catalog_merges_safe_annotations(tmp_path: Path) -> None:
    home = tmp_path / "home"
    sites_root = tmp_path / "sites"
    config_path = _write_config(home, sites_root)
    _write_catalog_stack(sites_root)
    annotations_path = home / ".config" / "homesrvctl" / "sites.yaml"
    annotations_path.write_text(
        yaml.safe_dump(
            {
                "sites": {
                    "app.example.com": {
                        "owner": "ops",
                        "repo": "git@example.invalid:ops/app.git",
                        "health_url": "https://app.example.com/healthz",
                        "expected_statuses": [200, "204"],
                        "source_project_paths": ["/srv/source/app"],
                        "secret_token": "do-not-print",
                    }
                }
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    config = load_config(config_path)

    site = get_site_info(config, "app.example.com", annotations_path=annotations_path)

    assert site["health_url"] == "https://app.example.com/healthz"
    assert site["expected_statuses"] == [200, 204]
    assert "/srv/source/app" in site["source_project_paths"]
    assert site["annotations"] == {
        "owner": "ops",
        "repo": "git@example.invalid:ops/app.git",
    }
    assert any("secret_token" in issue for issue in site["issues"])
    assert "do-not-print" not in json.dumps(site)


def test_sites_list_json_uses_compact_deterministic_shape(
    monkeypatch, tmp_path: Path
) -> None:
    home = tmp_path / "home"
    sites_root = tmp_path / "sites"
    _write_config(home, sites_root)
    _write_catalog_stack(sites_root)
    monkeypatch.setenv("HOME", str(home))

    result = CliRunner().invoke(app, ["sites", "list", "--json"])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["schema_version"] == "1"
    assert payload["action"] == "sites_list"
    assert payload["ok"] is True
    assert payload["sites_root"] == str(sites_root)
    assert payload["annotations_loaded"] is False
    assert payload["sites"] == [
        {
            "site": "app.example.com",
            "domain": "app.example.com",
            "deployment_kind": "site",
            "app": None,
            "component": None,
            "stack_dir": str(sites_root / "app.example.com"),
            "compose_path": str(sites_root / "app.example.com" / "docker-compose.yml"),
            "compose_file": "docker-compose.yml",
            "service_names": ["postgres", "web"],
            "health_url": "https://app.example.com/",
            "expected_statuses": [200, 301, 302, 403],
            "issues": [],
        }
    ]


def test_sites_info_json_reports_full_site(monkeypatch, tmp_path: Path) -> None:
    home = tmp_path / "home"
    sites_root = tmp_path / "sites"
    _write_config(home, sites_root)
    _write_catalog_stack(sites_root)
    monkeypatch.setenv("HOME", str(home))

    result = CliRunner().invoke(app, ["sites", "info", "app.example.com", "--json"])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["schema_version"] == "1"
    assert payload["action"] == "sites_info"
    assert payload["ok"] is True
    assert payload["site"]["site"] == "app.example.com"
    assert payload["site"]["services"][0]["name"] == "postgres"


def test_site_catalog_discovers_apps_root_and_annotation_backed_hostnames(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    sites_root = tmp_path / "sites"
    apps_root = tmp_path / "apps"
    volumes_root = tmp_path / "volumes"
    config_path = _write_config(home, sites_root)
    raw_config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    raw_config["apps_root"] = str(apps_root)
    raw_config["volumes_root"] = str(volumes_root)
    config_path.write_text(
        yaml.safe_dump(raw_config, sort_keys=False), encoding="utf-8"
    )
    stack_dir = apps_root / "tasktracker-web"
    stack_dir.mkdir(parents=True)
    volume_dir = volumes_root / "tasktracker-web" / "data"
    volume_dir.mkdir(parents=True)
    (stack_dir / "docker-compose.yml").write_text(
        yaml.safe_dump(
            {
                "services": {
                    "web": {
                        "image": "node:22",
                        "volumes": [f"{volume_dir}:/data"],
                    }
                }
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    annotations_path = home / ".config" / "homesrvctl" / "sites.yaml"
    annotations_path.write_text(
        yaml.safe_dump(
            {
                "sites": {
                    "tasks.example.com": {
                        "deployment_kind": "app",
                        "app": "tasktracker",
                        "component": "web",
                        "stack_dir": str(stack_dir),
                        "hostnames": ["tasks.example.com"],
                        "volume_paths": [str(volume_dir)],
                    }
                }
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    config = load_config(config_path)

    result = discover_site_catalog(config, annotations_path=annotations_path)
    annotated = get_site_info(
        config, "tasks.example.com", annotations_path=annotations_path
    )

    assert result.ok is True
    assert result.apps_root == apps_root
    assert result.volumes_root == volumes_root
    assert any(
        site["site"] == "tasktracker-web" and site["deployment_kind"] == "app"
        for site in result.sites
    )
    assert annotated["site"] == "tasks.example.com"
    assert annotated["deployment_kind"] == "app"
    assert annotated["app"] == "tasktracker"
    assert annotated["component"] == "web"
    assert annotated["stack_dir"] == str(stack_dir)
    assert str(volume_dir) in annotated["volume_paths"]

    unannotated_app = get_site_info(
        config, "tasktracker-web", annotations_path=annotations_path
    )
    assert unannotated_app["site"] == "tasktracker-web"
    assert unannotated_app["deployment_kind"] == "app"
    assert unannotated_app["stack_dir"] == str(stack_dir)

    plan = plan_site_operation(
        config, "restart", "tasktracker-web", annotations_path=annotations_path
    )
    assert plan.site == "tasktracker-web"
    assert plan.compose_path == str(stack_dir / "docker-compose.yml")


def test_site_catalog_validation_flags_missing_compose(tmp_path: Path) -> None:
    home = tmp_path / "home"
    sites_root = tmp_path / "sites"
    config_path = _write_config(home, sites_root)
    (sites_root / "empty.example.com").mkdir(parents=True)
    config = load_config(config_path)

    site = get_site_info(
        config,
        "empty.example.com",
        annotations_path=home / ".config" / "homesrvctl" / "missing-sites.yaml",
    )
    checks = validate_site_metadata(site)

    assert any(
        check.check == "compose_file_present" and not check.ok for check in checks
    )
    assert any(check.check == "services_present" and not check.ok for check in checks)


def test_sites_validate_json_exits_nonzero_for_missing_compose(
    monkeypatch, tmp_path: Path
) -> None:
    home = tmp_path / "home"
    sites_root = tmp_path / "sites"
    _write_config(home, sites_root)
    (sites_root / "empty.example.com").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))

    result = CliRunner().invoke(
        app, ["sites", "validate", "empty.example.com", "--json"]
    )

    assert result.exit_code == 1
    payload = json.loads(result.output)
    assert payload["schema_version"] == "1"
    assert payload["action"] == "sites_validate"
    assert payload["ok"] is False
    assert payload["site"] == "empty.example.com"
    assert any(
        check["check"] == "compose_file_present" and not check["ok"]
        for check in payload["checks"]
    )


def test_site_operation_plan_allows_restart_and_compose_up_for_valid_site(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    sites_root = tmp_path / "sites"
    config_path = _write_config(home, sites_root)
    _write_catalog_stack(sites_root)
    config = load_config(config_path)

    restart_plan = plan_site_operation(
        config,
        "restart",
        "app.example.com",
        annotations_path=home / ".config" / "homesrvctl" / "missing-sites.yaml",
    )
    up_plan = plan_site_operation(
        config,
        "compose-up",
        "app.example.com",
        annotations_path=home / ".config" / "homesrvctl" / "missing-sites.yaml",
    )

    assert restart_plan.allowed is True
    assert restart_plan.ok is True
    assert restart_plan.database_risk["level"] == "elevated"
    assert up_plan.allowed is True
    assert up_plan.expected_health_statuses == [200, 301, 302, 403]


def test_sites_plan_json_allows_image_only_compose_pull(
    monkeypatch, tmp_path: Path
) -> None:
    home = tmp_path / "home"
    sites_root = tmp_path / "sites"
    _write_config(home, sites_root)
    _write_image_only_stack(sites_root)
    monkeypatch.setenv("HOME", str(home))

    result = CliRunner().invoke(
        app,
        ["sites", "plan", "compose-pull", "image.example.com", "--json"],
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["schema_version"] == "1"
    assert payload["action"] == "sites_plan"
    assert payload["ok"] is True
    assert payload["site"] == "image.example.com"
    assert payload["domain"] == "image.example.com"
    assert payload["operation"] == "compose-pull"
    assert payload["allowed"] is True
    assert payload["services"] == ["web", "worker"]
    assert any(
        check["check"] == "compose_pull_image_policy" for check in payload["prechecks"]
    )


def test_sites_plan_json_denies_mixed_build_compose_pull_without_secrets(
    monkeypatch,
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    sites_root = tmp_path / "sites"
    _write_config(home, sites_root)
    _write_catalog_stack(sites_root)
    monkeypatch.setenv("HOME", str(home))

    result = CliRunner().invoke(
        app, ["sites", "plan", "compose-pull", "app.example.com", "--json"]
    )

    assert result.exit_code == 1
    payload = json.loads(result.output)
    assert payload["schema_version"] == "1"
    assert payload["action"] == "sites_plan"
    assert payload["ok"] is False
    assert payload["allowed"] is False
    assert "build/local-source services" in payload["reason"]
    assert payload["database_risk"]["has_database"] is True
    serialized = json.dumps(payload)
    assert "do-not-print" not in serialized
    assert "password" not in serialized
    assert "API_SECRET" not in serialized


def test_sites_plan_json_denies_missing_compose(monkeypatch, tmp_path: Path) -> None:
    home = tmp_path / "home"
    sites_root = tmp_path / "sites"
    _write_config(home, sites_root)
    (sites_root / "empty.example.com").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))

    result = CliRunner().invoke(
        app, ["sites", "plan", "restart", "empty.example.com", "--json"]
    )

    assert result.exit_code == 1
    payload = json.loads(result.output)
    assert payload["schema_version"] == "1"
    assert payload["action"] == "sites_plan"
    assert payload["ok"] is False
    assert payload["allowed"] is False
    assert any(
        check["check"] == "compose_file_present" and not check["ok"]
        for check in payload["prechecks"]
    )
