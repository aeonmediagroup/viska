"""Installed models: storage paths in the XDG data dir, install checks."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import platformdirs

from viska.core.models.catalog import Catalog, CatalogModel


def models_dir(override: str = "") -> Path:
    """Storage location; the setting `models_dir` overrides the XDG default."""
    if override:
        return Path(override).expanduser()
    return Path(platformdirs.user_data_dir("viska")) / "models"


def experimental_dir() -> Path:
    return Path(platformdirs.user_data_dir("viska")) / "experimental"


def external_runtime_dir(model: CatalogModel) -> Path:
    runtime = model.runtime or model.engine
    return experimental_dir() / f"{runtime}-venv"


def external_runtime_python(model: CatalogModel) -> Path:
    executable = "python.exe" if sys.platform == "win32" else "python"
    bindir = "Scripts" if sys.platform == "win32" else "bin"
    return external_runtime_dir(model) / bindir / executable


RUNTIME_ENGINE = "runtime"  # synthetic models for pinned downloadable runtimes


def is_runtime_model(model: CatalogModel) -> bool:
    return model.engine == RUNTIME_ENGINE


def _is_dir_package(model: CatalogModel) -> bool:
    """Packages that extract into a directory and record a file count."""
    if is_runtime_model(model):
        return True
    return model.unpack and model.url.endswith((".tar.bz2", ".tbz2", ".tbz"))


def model_path(model: CatalogModel, directory: Path) -> Path:
    if is_runtime_model(model):
        return directory / "runtimes" / model.id
    if not model.downloadable:
        return external_runtime_dir(model)
    if model.files:
        return directory / model.id  # multi-file models live in a directory
    if model.unpack:
        # tar.bz2 packages with a directory payload use a directory; zip
        # single-payload packages use a single file (kept for compat).
        if model.url.endswith((".tar.bz2", ".tbz2", ".tbz")):
            return directory / model.id
        return directory / f"{model.id}.bin"
    suffix = Path(model.url).suffix or ".bin"
    return directory / f"{model.id}{suffix}"


def sidecar_path(model: CatalogModel, directory: Path) -> Path:
    """Install record for unpacked models (extracted size differs from the pin)."""
    if is_runtime_model(model):
        return directory / "runtimes" / f"{model.id}.installed.json"
    return directory / f"{model.id}.installed.json"


def record_install(model: CatalogModel, directory: Path) -> None:
    path = model_path(model, directory)
    if _is_dir_package(model):
        files = [p for p in path.rglob("*") if p.is_file()]
        sidecar_path(model, directory).write_text(
            json.dumps({"file_count": len(files)}), encoding="utf-8"
        )
    else:
        sidecar_path(model, directory).write_text(
            json.dumps({"size": path.stat().st_size}), encoding="utf-8"
        )


def is_installed(model: CatalogModel, directory: Path) -> bool:
    """Cheap check: file exists with the pinned size (hash is verified on download)."""
    if not model.downloadable:
        return external_runtime_python(model).exists()
    path = model_path(model, directory)
    if model.files:
        try:
            return all(
                (path / f.name).stat().st_size == f.size_bytes for f in model.files
            )
        except OSError:
            return False
    if _is_dir_package(model):
        # Directory package: the sidecar records the extracted file count.
        if not path.is_dir():
            return False
        try:
            recorded = json.loads(sidecar_path(model, directory).read_text(encoding="utf-8"))
            return recorded.get("file_count") and any(path.iterdir())
        except (OSError, json.JSONDecodeError):
            return False
    try:
        actual = path.stat().st_size
    except OSError:
        return False
    if not model.unpack:
        return actual == model.size_bytes
    # zip single-payload packages: the .bin has the recorded size.
    try:
        recorded = json.loads(sidecar_path(model, directory).read_text(encoding="utf-8"))
        return actual == recorded.get("size")
    except (OSError, json.JSONDecodeError):
        return False


def installed_models(catalog: Catalog, directory: Path) -> tuple[CatalogModel, ...]:
    return tuple(m for m in catalog.models if is_installed(m, directory))


def select_model(
    catalog: Catalog,
    directory: Path,
    preferred_id: str = "",
    language_hint: str = "auto",
    require_language: bool = False,
) -> CatalogModel | None:
    """The model to dictate with.

    A language hint means the active dictation language is intentional. In
    that case, prefer installed models that can actually handle that language
    before honoring the legacy global model_id from older releases.
    """
    preferred = catalog.by_id(preferred_id) if preferred_id else None
    preferred_installed = (
        preferred is not None and is_installed(preferred, directory)
    )
    installed = installed_models(catalog, directory)
    if not installed:
        return None
    if require_language or language_hint not in ("", "auto"):
        matching = [m for m in installed if m.supports_language(language_hint)]
        if preferred_installed and preferred is not None and preferred in matching:
            return preferred
        if matching:
            recommended_matching = [m for m in matching if m.recommended]
            if recommended_matching:
                return recommended_matching[0]
            return max(matching, key=lambda m: m.size_bytes)
        if require_language:
            return None
    if preferred_installed and preferred is not None:
        return preferred
    recommended = [m for m in installed if m.recommended]
    if recommended:
        return recommended[0]
    return max(installed, key=lambda m: m.size_bytes)


def verify_checksum(model: CatalogModel, directory: Path) -> bool:
    """Full sha256 verification (slow on big files; used after download)."""
    path = model_path(model, directory)
    try:
        digest = hashlib.sha256()
        with path.open("rb") as fh:
            while chunk := fh.read(1 << 20):
                digest.update(chunk)
        return digest.hexdigest() == model.sha256
    except OSError:
        return False
