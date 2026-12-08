"""Model catalog: bundled models.json merged with the user's drop-in file.

Every entry is pinned (exact URL, sha256, byte size, license) — adding a
model is a catalog change, not a code change. A `models.user.json` in
the XDG config dir is merged over the bundled catalog by id (Speech
Note's most-loved power feature, kept deliberately). Invalid entries are
skipped and reported, never fatal.
"""

from __future__ import annotations

import json
import platform
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import platformdirs

BUNDLED_CATALOG = Path(__file__).parent.parent.parent / "data" / "models.json"

_SHA256 = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True)
class ModelLicense:
    id: str
    url: str


@dataclass(frozen=True)
class CatalogFile:
    """One artifact of a multi-file model (e.g. CTranslate2 directories)."""

    name: str  # filename inside the model directory
    url: str
    sha256: str
    size_bytes: int


@dataclass(frozen=True)
class CatalogModel:
    id: str
    name: str
    engine: str
    format: str
    languages: tuple[str, ...]
    tier: str
    recommended: bool
    url: str
    sha256: str
    size_bytes: int
    license: ModelLicense
    unpack: bool = False  # artifact is a zip; the payload is extracted after verify
    files: tuple[CatalogFile, ...] = ()  # multi-file models (CT2 dirs); url/sha unused
    blurb: tuple[tuple[str, str], ...] = ()  # ((lang, one-liner), …) for the Models view
    downloadable: bool = True  # false = installed through an external runtime
    runtime: str = ""  # external runtime directory name, e.g. "parakeet"
    model_ref: str = ""  # provider model id, e.g. "nvidia/parakeet-tdt-0.6b-v3"
    platforms: tuple[str, ...] = ()  # e.g. ("darwin-arm64",); empty = every platform

    def supports_language(self, code: str) -> bool:
        return "multi" in self.languages or code in self.languages

    def blurb_for(self, ui_language: str) -> str:
        texts = dict(self.blurb)
        return texts.get(ui_language) or texts.get("en", "")


@dataclass(frozen=True)
class Catalog:
    models: tuple[CatalogModel, ...]
    problems: tuple[str, ...]

    def by_id(self, model_id: str) -> CatalogModel | None:
        return next((m for m in self.models if m.id == model_id), None)

    def for_language(self, code: str) -> tuple[CatalogModel, ...]:
        return tuple(m for m in self.models if m.supports_language(code))


def current_platform() -> str:
    """Platform id such as ``darwin-arm64`` or ``windows-x86_64``; "" if unknown."""
    if sys.platform == "darwin":
        system = "darwin"
    elif sys.platform.startswith("linux"):
        system = "linux"
    elif sys.platform in ("win32", "cygwin"):
        system = "windows"
    else:
        return ""
    machine = platform.machine().lower()
    if machine in ("amd64", "x86_64", "x64"):
        arch = "x86_64"
    elif machine in ("arm64", "aarch64"):
        arch = "arm64"
    else:
        return ""
    return f"{system}-{arch}"


def user_catalog_path() -> Path:
    return Path(platformdirs.user_config_dir("viska")) / "models.user.json"


def _parse_model(raw: object) -> CatalogModel | str:
    """A CatalogModel, or a string describing why the entry was rejected."""
    if not isinstance(raw, dict):
        return f"entry is not an object: {raw!r}"
    model_id = raw.get("id")
    if not isinstance(model_id, str) or not model_id:
        return f"entry without a valid id: {raw!r}"
    try:
        lic = raw["license"]
        languages = raw["languages"]
        files: list[CatalogFile] = []
        for entry in raw.get("files") or []:
            if not isinstance(entry, dict):
                return f"{model_id}: files entries must be objects"
            f_url, f_sha = entry.get("url"), entry.get("sha256")
            f_name, f_size = entry.get("name"), entry.get("size_bytes")
            if not (isinstance(f_url, str) and f_url.startswith("https://")):
                return f"{model_id}: file url must be https"
            if not (isinstance(f_sha, str) and _SHA256.fullmatch(f_sha)):
                return f"{model_id}: file sha256 must be 64 lowercase hex chars"
            if not (isinstance(f_name, str) and f_name and "/" not in f_name):
                return f"{model_id}: file name must be a plain filename"
            if not (isinstance(f_size, int) and f_size > 0):
                return f"{model_id}: file size_bytes must be a positive integer"
            files.append(CatalogFile(f_name, f_url, f_sha, f_size))
        downloadable = bool(raw.get("downloadable", True))
        if files:
            url = str(raw.get("url", ""))  # informational for multi-file models
            sha256 = ""
            size = sum(f.size_bytes for f in files)
        elif not downloadable:
            url = raw["url"]
            size = raw["size_bytes"]
            sha256 = str(raw.get("sha256", ""))
            if not (isinstance(url, str) and url.startswith("https://")):
                return f"{model_id}: url must be https"
            if not (isinstance(size, int) and size > 0):
                return f"{model_id}: size_bytes must be a positive integer"
        else:
            url = raw["url"]
            sha256 = raw["sha256"]
            size = raw["size_bytes"]
            if not (isinstance(url, str) and url.startswith("https://")):
                return f"{model_id}: url must be https"
            if not (isinstance(sha256, str) and _SHA256.fullmatch(sha256)):
                return f"{model_id}: sha256 must be 64 lowercase hex chars"
            if not (isinstance(size, int) and size > 0):
                return f"{model_id}: size_bytes must be a positive integer"
        if not (isinstance(languages, list) and languages and all(
            isinstance(lang, str) for lang in languages
        )):
            return f"{model_id}: languages must be a non-empty string list"
        if not (isinstance(lic, dict) and isinstance(lic.get("id"), str)):
            return f"{model_id}: license.id is required"
        platforms = raw.get("platforms", [])
        if not (isinstance(platforms, list) and all(isinstance(p, str) for p in platforms)):
            return f"{model_id}: platforms must be a list of strings"
        return CatalogModel(
            id=model_id,
            name=str(raw.get("name", model_id)),
            engine=str(raw.get("engine", "whispercpp")),
            format=str(raw.get("format", "")),
            languages=tuple(languages),
            tier=str(raw.get("tier", "")),
            recommended=bool(raw.get("recommended", False)),
            url=url,
            sha256=sha256,
            size_bytes=size,
            license=ModelLicense(id=lic["id"], url=str(lic.get("url", ""))),
            unpack=bool(raw.get("unpack", False)),
            files=tuple(files),
            blurb=tuple(
                (str(k), str(v))
                for k, v in (raw.get("blurb") or {}).items()
                if isinstance(k, str) and isinstance(v, str)
            ),
            downloadable=downloadable,
            runtime=str(raw.get("runtime", "")),
            model_ref=str(raw.get("model_ref", "")),
            platforms=tuple(platforms),
        )
    except KeyError as exc:
        return f"{model_id}: missing required field {exc}"


def _load_file(path: Path) -> tuple[list[CatalogModel], list[str]]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return [], []
    except (OSError, json.JSONDecodeError) as exc:
        return [], [f"{path.name}: unreadable ({exc})"]
    entries = raw.get("models") if isinstance(raw, dict) else None
    if not isinstance(entries, list):
        return [], [f"{path.name}: no 'models' list"]
    models: list[CatalogModel] = []
    problems: list[str] = []
    for entry in entries:
        parsed = _parse_model(entry)
        if isinstance(parsed, CatalogModel):
            models.append(parsed)
        else:
            problems.append(f"{path.name}: {parsed}")
    return models, problems


def load_catalog(user_path: Path | None = None, platform: str | None = None) -> Catalog:
    """Bundled catalog with user entries merged over it by id.

    Models whose ``platforms`` exclude ``platform`` (default: this computer) are
    left out; that is not a problem, the model is just not offered here.
    """
    bundled, problems = _load_file(BUNDLED_CATALOG)
    user, user_problems = _load_file(user_path or user_catalog_path())
    problems.extend(user_problems)
    merged = {m.id: m for m in bundled}
    for model in user:
        merged[model.id] = model
    here = current_platform() if platform is None else platform
    # A model that does not run on this platform is simply not offered.
    offered = tuple(m for m in merged.values() if not m.platforms or here in m.platforms)
    return Catalog(models=offered, problems=tuple(problems))
