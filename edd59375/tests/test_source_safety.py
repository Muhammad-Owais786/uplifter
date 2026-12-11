from __future__ import annotations

from pathlib import Path

import pytest

from dotnet_migrator.config import Settings
from dotnet_migrator.domain.errors import UnsafeSourceError
from dotnet_migrator.services.source import SourceManager, create_run_workspace


class RecordingRunner:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def run(self, args: list[str], *, cwd: Path):
        self.calls.append(args)
        raise AssertionError("Runner should not be called")


def test_local_source_allowlist_rejects_outside_path(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    settings = Settings(
        _env_file=None,
        allowed_local_source_roots=[allowed],
        allowed_git_hosts=[],
    )
    manager = SourceManager(settings, RecordingRunner())  # type: ignore[arg-type]

    with pytest.raises(UnsafeSourceError, match="outside the configured allowlist"):
        manager.prepare(kind="local", location=str(source), ref="", destination=tmp_path / "run")


def test_git_host_allowlist_and_ref_validation(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        allowed_git_hosts=["github.com"],
        allowed_local_source_roots=[],
    )
    manager = SourceManager(settings, RecordingRunner())  # type: ignore[arg-type]
    with pytest.raises(UnsafeSourceError, match="not allowlisted"):
        manager.prepare(
            kind="git",
            location="https://example.com/repo.git",
            ref="main",
            destination=tmp_path / "run",
        )
    with pytest.raises(UnsafeSourceError, match="unsupported characters"):
        manager.prepare(
            kind="git",
            location="https://github.com/example/repo.git",
            ref="main;calc",
            destination=tmp_path / "run",
        )


def test_local_copy_rejects_symlinks(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    target = tmp_path / "outside.txt"
    target.write_text("outside", encoding="utf-8")
    link = source / "link.txt"
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("Symlink creation is not permitted on this system")
    settings = Settings(
        _env_file=None,
        allowed_git_hosts=[],
        allowed_local_source_roots=[],
    )
    manager = SourceManager(settings, RecordingRunner())  # type: ignore[arg-type]

    with pytest.raises(UnsafeSourceError, match="Symlinks"):
        manager.prepare(kind="local", location=str(source), ref="", destination=tmp_path / "run")


def test_workspace_tenant_is_sanitized(tmp_path: Path) -> None:
    workspace = create_run_workspace(tmp_path, "../../tenant/name", "run-id")
    assert workspace.is_relative_to(tmp_path.resolve())
    assert workspace.parent.name != "tenant/name"
    assert workspace.name == "run-id"
