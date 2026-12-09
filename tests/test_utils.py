from __future__ import annotations

import pytest
import typer

from homesrvctl.utils import (
    hostname_to_safe_name,
    is_internal_hostname,
    is_internal_stack,
    validate_bare_domain,
    validate_hostname,
    validate_stack_name,
)


def test_hostname_to_safe_name() -> None:
    assert hostname_to_safe_name("test.example.com") == "test-example-com"


def test_validate_hostname_accepts_valid_hostname() -> None:
    assert validate_hostname("notes.example.com") == "notes.example.com"


def test_validate_hostname_rejects_scheme() -> None:
    with pytest.raises(typer.BadParameter):
        validate_hostname("https://example.com")


def test_validate_bare_domain_accepts_domain() -> None:
    assert validate_bare_domain("example.com") == "example.com"


def test_validate_bare_domain_rejects_subdomain() -> None:
    with pytest.raises(typer.BadParameter):
        validate_bare_domain("notes.example.com")


def test_validate_stack_name_accepts_hostnames_and_app_names() -> None:
    assert validate_stack_name("notes.example.com") == "notes.example.com"
    assert validate_stack_name("automatethought-v1.internal") == "automatethought-v1.internal"
    assert validate_stack_name("filedrop") == "filedrop"
    assert validate_stack_name("tasktracker-sync") == "tasktracker-sync"


def test_validate_stack_name_rejects_path_traversal_and_wildcards() -> None:
    for bad in ("../etc", "foo/bar", "*.example.com", "https://example.com", "..", ""):
        with pytest.raises(typer.BadParameter):
            validate_stack_name(bad)


def test_is_internal_hostname_and_stack_detection() -> None:
    assert is_internal_hostname("automatethought-v1.internal") is True
    assert is_internal_hostname("cms.tailnet.ts.net") is True
    assert is_internal_hostname("filedrop") is True
    assert is_internal_hostname("example.com") is False

    assert is_internal_stack("automatethought-v1.internal") is True
    assert is_internal_stack("filedrop", deployment_kind="app") is True
    assert is_internal_stack("example.com") is False
    assert is_internal_stack("example.com", local_config={"exposure": "internal"}) is True
    assert is_internal_stack("example.com", local_config={"exposure": "tailscale"}) is True
    assert is_internal_stack("example.com", local_config={"public": False}) is True
    assert is_internal_stack("automatethought-v1.internal", local_config={"exposure": "public"}) is False
