from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from ..config import Settings
from ..domain.enums import ProjectSourceKind
from ..domain.errors import SourceAccessError, UnsafeSourceError
from .commands import CommandRunner


@dataclass(frozen=True)
class PreparedSource:
    path: Path
    commit: str
    temporary: bool


class SourceManager:
    def __init__(self, settings: Settings, runner: CommandRunner) -> None:
        self.settings = settings
        self.runner = runner

    def prepare(self, *, kind: str, location: str, ref: str, destination: Path) -> PreparedSource:
        destination.mkdir(parents=True, exist_ok=True)
        if kind == ProjectSourceKind.GIT:
            return self._clone(location, ref, destination)
        if kind in {ProjectSourceKind.LOCAL, ProjectSourceKind.UPLOAD}:
            return self._copy(
                location,
                destination,
                enforce_allowlist=kind == ProjectSourceKind.LOCAL,
            )
        raise SourceAccessError(f"Unsupported source kind: {kind}")

    def _clone(self, location: str, ref: str, destination: Path) -> PreparedSource:
        parsed = urlparse(location)
        if parsed.scheme not in {"https", "ssh", "git", "file"}:
            raise UnsafeSourceError("Git source must use https, ssh, git, or file scheme")
        if parsed.scheme != "file":
            host = parsed.hostname or ""
            if self.settings.allowed_git_hosts and host not in self.settings.allowed_git_hosts:
                raise UnsafeSourceError(f"Git host is not allowlisted: {host}")
            if not host and parsed.scheme in {"https", "ssh", "git"}:
                raise UnsafeSourceError("Git source has no host")
        if ref and not re.fullmatch(r"[A-Za-z0-9._/\-]+", ref):
            raise UnsafeSourceError("Git ref contains unsupported characters")
        checkout = destination / "source"
        args = [self.settings.git_cli, "clone", "--depth", "1"]
        if ref:
            args.extend(["--branch", ref])
        args.extend(["--", location, str(checkout)])
        result = self.runner.run(args, cwd=destination)
        if not result.succeeded:
            raise SourceAccessError(f"Git clone failed: {result.stderr[-2000:]}")
        commit_result = self.runner.run(
            [self.settings.git_cli, "rev-parse", "HEAD"],
            cwd=checkout,
        )
        commit = commit_result.stdout.strip() if commit_result.succeeded else ""
        _reject_symlinks(checkout)
        return PreparedSource(path=checkout, commit=commit, temporary=True)

    def _copy(
        self, location: str, destination: Path, *, enforce_allowlist: bool = True
    ) -> PreparedSource:
        source = Path(location).expanduser().resolve()
        if not source.is_dir():
            raise SourceAccessError(f"Local source directory does not exist: {source}")
        if enforce_allowlist and self.settings.allowed_local_source_roots:
            allowed = any(
                source.is_relative_to(root.resolve())
                for root in self.settings.allowed_local_source_roots
            )
            if not allowed:
                raise UnsafeSourceError("Local source is outside the configured allowlist")
        _reject_symlinks(source)
        checkout = destination / "source"
        shutil.copytree(
            source,
            checkout,
            symlinks=False,
            ignore=shutil.ignore_patterns(".git", "bin", "obj", ".vs", "packages"),
        )
        return PreparedSource(path=checkout, commit="", temporary=True)


def _reject_symlinks(root: Path) -> None:
    for path in root.rglob("*"):
        if path.is_symlink():
            raise UnsafeSourceError(f"Symlinks are not accepted in source trees: {path}")


def create_run_workspace(root: Path, tenant_id: str, run_id: str, *, reset: bool = False) -> Path:
    safe_tenant = re.sub(r"[^A-Za-z0-9_.-]", "_", tenant_id)
    safe_run = re.sub(r"[^A-Za-z0-9_.-]", "_", run_id)
    path = root.resolve() / safe_tenant / safe_run
    if reset and path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=not reset)
    return path
