from __future__ import annotations

import difflib
from pathlib import Path

_IGNORED = {".git", "bin", "obj", "packages", ".vs"}


def create_diff(before: Path, after: Path) -> str:
    before_files = _files(before)
    after_files = _files(after)
    chunks: list[str] = []
    for relative in sorted(before_files.keys() | after_files.keys()):
        old = before_files.get(relative)
        new = after_files.get(relative)
        if old == new:
            continue
        old_lines = old.decode("utf-8", errors="replace").splitlines(keepends=True) if old else []
        new_lines = new.decode("utf-8", errors="replace").splitlines(keepends=True) if new else []
        chunks.extend(
            difflib.unified_diff(
                old_lines,
                new_lines,
                fromfile=f"a/{relative}" if old is not None else "/dev/null",
                tofile=f"b/{relative}" if new is not None else "/dev/null",
            )
        )
    return "".join(chunks)


def _files(root: Path) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    for path in root.rglob("*"):
        if not path.is_file() or any(part in _IGNORED for part in path.parts):
            continue
        if path.stat().st_size > 5_000_000:
            continue
        files[path.relative_to(root).as_posix()] = path.read_bytes()
    return files
