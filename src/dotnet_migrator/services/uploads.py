from __future__ import annotations

import re
import shutil
import stat
import zipfile
from pathlib import Path, PurePosixPath
from uuid import uuid4

from fastapi import UploadFile

from ..config import Settings
from ..domain.errors import UnsafeSourceError, ValidationError

_COPY_CHUNK_BYTES = 1024 * 1024
_WINDOWS_RESERVED = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def import_directory(settings: Settings, tenant_id: str, project_id: str) -> Path:
    return (
        settings.workspace_root.resolve()
        / "imports"
        / _safe_component(tenant_id)
        / _safe_component(project_id)
    )


def save_project_upload(
    upload: UploadFile,
    *,
    settings: Settings,
    tenant_id: str,
    project_id: str,
) -> Path:
    destination = import_directory(settings, tenant_id, project_id)
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = destination.parent / f".{destination.name}.{uuid4().hex}.tmp"
    staging.mkdir()
    try:
        archive_path = staging / "upload.zip"
        _save_bounded_upload(upload, archive_path, settings.max_upload_bytes)
        source = staging / "source"
        source.mkdir()
        _extract_archive(archive_path, source, settings)
        _reject_symlinks(source)
        staging.rename(destination)
        return (destination / "source").resolve()
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def delete_project_upload(
    *,
    settings: Settings,
    tenant_id: str,
    project_id: str,
    location: str,
) -> None:
    expected = import_directory(settings, tenant_id, project_id)
    source = Path(location).resolve()
    if not source.is_relative_to(expected):
        raise UnsafeSourceError("Imported project path is outside its tenant workspace")
    if expected.is_symlink():
        raise UnsafeSourceError("Imported project directory cannot be a symlink")
    if expected.exists():
        shutil.rmtree(expected)


def _safe_component(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", value)


def _save_bounded_upload(upload: UploadFile, destination: Path, max_bytes: int) -> None:
    size = 0
    with destination.open("wb") as output:
        while chunk := upload.file.read(_COPY_CHUNK_BYTES):
            size += len(chunk)
            if size > max_bytes:
                raise ValidationError(f"ZIP upload exceeds the {max_bytes}-byte limit.")
            output.write(chunk)
    if size == 0:
        raise ValidationError("ZIP upload is empty.")


def _extract_archive(archive_path: Path, destination: Path, settings: Settings) -> None:
    try:
        archive = zipfile.ZipFile(archive_path)
    except (zipfile.BadZipFile, OSError) as exc:
        raise ValidationError("Uploaded file is not a valid ZIP archive.") from exc

    with archive:
        entries = archive.infolist()
        if len(entries) > settings.max_upload_entries:
            raise ValidationError(
                f"ZIP archive exceeds the {settings.max_upload_entries}-entry limit."
            )
        declared_total = sum(item.file_size for item in entries if not item.is_dir())
        if declared_total > settings.max_upload_extracted_bytes:
            raise ValidationError("ZIP archive exceeds the extracted-size limit.")
        seen: set[str] = set()
        written_total = 0
        for item in entries:
            relative = _safe_archive_path(item)
            key = relative.as_posix().casefold()
            if key in seen and not item.is_dir():
                raise UnsafeSourceError("ZIP archive contains duplicate file paths.")
            seen.add(key)
            target = destination.joinpath(*relative.parts)
            if item.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            if item.file_size > 0 and item.compress_size > 0:
                ratio = item.file_size / item.compress_size
                if ratio > settings.max_upload_compression_ratio:
                    raise UnsafeSourceError("ZIP archive has an unsafe compression ratio.")
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                with archive.open(item) as source, target.open("xb") as output:
                    while chunk := source.read(_COPY_CHUNK_BYTES):
                        written_total += len(chunk)
                        if written_total > settings.max_upload_extracted_bytes:
                            raise ValidationError("ZIP archive exceeds the extracted-size limit.")
                        output.write(chunk)
            except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
                raise ValidationError("ZIP archive could not be extracted safely.") from exc


def _safe_archive_path(item: zipfile.ZipInfo) -> PurePosixPath:
    name = item.filename.replace("\\", "/")
    if not name or "\x00" in name or name.startswith("/") or ":" in name:
        raise UnsafeSourceError("ZIP archive contains an unsafe path.")
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts:
        raise UnsafeSourceError("ZIP archive contains a path-traversal entry.")
    for part in path.parts:
        normalized = part.rstrip(" .").upper()
        if not part or normalized in _WINDOWS_RESERVED or part.endswith((" ", ".")):
            raise UnsafeSourceError("ZIP archive contains an invalid Windows path.")
    mode = item.external_attr >> 16
    if stat.S_ISLNK(mode) or item.flag_bits & 0x1:
        raise UnsafeSourceError("ZIP archive contains a symlink or encrypted entry.")
    return path


def _reject_symlinks(root: Path) -> None:
    for path in root.rglob("*"):
        if path.is_symlink():
            raise UnsafeSourceError("Symlinks are not accepted in uploaded source trees.")
