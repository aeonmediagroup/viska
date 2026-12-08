"""Platform-gated catalog entries, pinned runtimes, runtime download and extraction."""

from __future__ import annotations

import hashlib
import io
import json
import os
import sys
import tarfile
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

import viska.core.models.catalog as catalog_mod
import viska.core.runtimes as runtimes_mod
from viska.core.models.catalog import CatalogModel, ModelLicense, _parse_model, load_catalog
from viska.core.models.downloader import DownloadManager
from viska.core.models.registry import is_installed, model_path, sidecar_path
from viska.core.runtimes import (
    RuntimePin,
    load_runtime_pins,
    parse_cpu_flags,
    runtime_executable,
    runtime_for_model,
    runtime_install_dir,
    runtime_installed,
    runtime_model,
    runtimes_dir,
    select_runtime,
)

COHERE_IDS = ("cohere-transcribe-2-q8_0", "cohere-transcribe-2-nano-q8_0")


def _entry(**extra: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "id": "m", "name": "M", "languages": ["en"], "license": {"id": "MIT"},
        "url": "https://example.org/m.bin", "sha256": "0" * 64, "size_bytes": 1,
    }
    entry.update(extra)
    return entry


# -- catalog ---------------------------------------------------------------------------


class TestPlatforms:
    def test_platforms_field_is_parsed(self) -> None:
        model = _parse_model(_entry(platforms=["linux-x86_64", "darwin-arm64"]))
        assert isinstance(model, CatalogModel)
        assert model.platforms == ("linux-x86_64", "darwin-arm64")
        plain = _parse_model(_entry())
        assert isinstance(plain, CatalogModel) and plain.platforms == ()

    @pytest.mark.parametrize("bad", ["linux-x86_64", [1, 2], {"a": 1}, None])
    def test_invalid_platforms_make_the_entry_invalid(self, bad: Any) -> None:
        assert isinstance(_parse_model(_entry(platforms=bad)), str)

    @pytest.mark.parametrize(
        ("system", "machine", "expected"),
        [
            ("darwin", "arm64", "darwin-arm64"),
            ("darwin", "x86_64", "darwin-x86_64"),
            ("linux", "x86_64", "linux-x86_64"),
            ("linux", "aarch64", "linux-arm64"),
            ("win32", "AMD64", "windows-x86_64"),
            ("win32", "ARM64", "windows-arm64"),
            ("linux", "riscv64", ""),
            ("freebsd14", "x86_64", ""),
        ],
    )
    def test_current_platform(
        self, monkeypatch: pytest.MonkeyPatch, system: str, machine: str, expected: str
    ) -> None:
        monkeypatch.setattr(sys, "platform", system)
        monkeypatch.setattr(catalog_mod.platform, "machine", lambda: machine)
        assert catalog_mod.current_platform() == expected

    def test_load_catalog_drops_models_for_other_platforms(self, tmp_path: Path) -> None:
        user = tmp_path / "models.user.json"
        user.write_text(json.dumps({"models": [
            _entry(id="only-mac", platforms=["darwin-arm64"]),
            _entry(id="only-linux", platforms=["linux-x86_64"]),
            _entry(id="everywhere"),
        ]}))
        mac = load_catalog(user_path=user, platform="darwin-arm64")
        assert mac.by_id("only-mac") and mac.by_id("everywhere")
        assert mac.by_id("only-linux") is None
        assert not mac.problems  # dropping is not a problem
        other = load_catalog(user_path=user, platform="linux-arm64")
        assert other.by_id("only-mac") is None and other.by_id("everywhere")

    def test_default_platform_is_the_current_one(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setattr(catalog_mod, "current_platform", lambda: "linux-arm64")
        catalog = load_catalog(user_path=tmp_path / "none.json")
        assert all(m.engine != "cohere" for m in catalog.models)


class TestCohereEntries:
    def test_both_entries_come_first_and_parse(self) -> None:
        catalog = load_catalog(user_path=Path("/nonexistent.json"), platform="darwin-arm64")
        assert not catalog.problems
        assert tuple(m.id for m in catalog.models[:2]) == COHERE_IDS

    def test_entry_fields(self) -> None:
        catalog = load_catalog(user_path=Path("/nonexistent.json"), platform="windows-x86_64")
        big = catalog.by_id(COHERE_IDS[0])
        nano = catalog.by_id(COHERE_IDS[1])
        assert big is not None and nano is not None
        for model in (big, nano):
            assert model.engine == "cohere" and model.runtime == "crispasr"
            assert model.platforms == ("darwin-arm64", "linux-x86_64", "windows-x86_64")
            assert len(model.languages) == 14
            assert model.license.id == "Apache-2.0"
            assert "/resolve/" in model.url and len(model.sha256) == 64
            assert not model.recommended
        assert big.tier == "large" and nano.tier == "small"
        assert big.size_bytes == 2313732064 and nano.size_bytes == 504498240

    def test_not_offered_on_unsupported_platforms(self) -> None:
        for platform in ("linux-arm64", "darwin-x86_64", "windows-arm64", ""):
            catalog = load_catalog(user_path=Path("/nonexistent.json"), platform=platform)
            assert all(m.engine != "cohere" for m in catalog.models)

    @pytest.mark.parametrize("code", ["sv", "auto", "ru"])
    def test_no_swedish_russian_or_auto(self, code: str) -> None:
        catalog = load_catalog(user_path=Path("/nonexistent.json"), platform="darwin-arm64")
        for model_id in COHERE_IDS:
            model = catalog.by_id(model_id)
            assert model is not None and not model.supports_language(code)

    def test_supports_the_fourteen_languages(self) -> None:
        catalog = load_catalog(user_path=Path("/nonexistent.json"), platform="darwin-arm64")
        model = catalog.by_id(COHERE_IDS[0])
        assert model is not None
        languages = ("ar", "de", "el", "en", "es", "fr", "it", "ja", "ko", "nl", "pl", "pt")
        for code in (*languages, "vi", "zh"):
            assert model.supports_language(code)
        assert not model.supports_language("multi")


# -- runtime pins ----------------------------------------------------------------------


class TestPins:
    def test_all_pins_load(self) -> None:
        pins = load_runtime_pins()
        assert [p.id for p in pins] == [
            "crispasr-0.8.57-macos-arm64",
            "crispasr-0.8.57-linux-x86_64",
            "crispasr-0.8.57-linux-x86_64-legacy",
            "crispasr-0.8.57-windows-x86_64",
            "crispasr-0.8.57-windows-x86_64-legacy",
        ]
        for pin in pins:
            assert pin.runtime == "crispasr" and pin.version == "0.8.57"
            assert pin.url == (
                "https://github.com/CrispStrobe/CrispASR/releases/download/v0.8.57/"
                + pin.url.rsplit("/", 1)[1]
            )
            assert len(pin.sha256) == 64 and pin.size_bytes > 0
            assert "\\" not in pin.executable
            assert pin.license.id == "MIT"
        assert pins[0].executable == "crispasr-macos-arm64/crispasr"
        assert pins[3].executable.endswith("/crispasr.exe")

    def test_unreadable_pin_file(self, tmp_path: Path) -> None:
        assert load_runtime_pins(tmp_path / "missing.json") == ()
        bad = tmp_path / "bad.json"
        bad.write_text("{nope")
        assert load_runtime_pins(bad) == ()

    @pytest.mark.parametrize(
        ("platform", "flags", "expected"),
        [
            ("darwin-arm64", frozenset(), "crispasr-0.8.57-macos-arm64"),
            ("linux-x86_64", frozenset({"avx2"}), "crispasr-0.8.57-linux-x86_64"),
            ("linux-x86_64", frozenset({"sse4_2"}), "crispasr-0.8.57-linux-x86_64-legacy"),
            ("linux-x86_64", frozenset(), "crispasr-0.8.57-linux-x86_64-legacy"),
            ("windows-x86_64", frozenset({"avx2"}), "crispasr-0.8.57-windows-x86_64"),
            ("windows-x86_64", frozenset(), "crispasr-0.8.57-windows-x86_64-legacy"),
            ("linux-arm64", frozenset({"avx2"}), None),
            ("darwin-x86_64", frozenset(), None),
            ("", frozenset(), None),
        ],
    )
    def test_select_runtime(
        self, platform: str, flags: frozenset[str], expected: str | None
    ) -> None:
        pin = select_runtime("crispasr", platform, flags)
        assert (pin.id if pin else None) == expected

    def test_unknown_runtime_is_never_selected(self) -> None:
        assert select_runtime("other", "darwin-arm64", frozenset()) is None

    def test_cpuinfo_parsing(self) -> None:
        text = (
            "processor\t: 0\nmodel name\t: Test CPU\n"
            "flags\t\t: fpu vme sse sse2 avx avx2 fma\nbogomips\t: 1\n\n"
            "processor\t: 1\nflags\t\t: fpu\n"
        )
        expected = frozenset(["fpu", "vme", "sse", "sse2", "avx", "avx2", "fma"])
        assert parse_cpu_flags(text) == expected
        assert parse_cpu_flags("model name : x\n") == frozenset()
        assert "avx2" not in parse_cpu_flags("flags : sse4_2 avx\n")

    def test_cpu_flags_never_raise(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(sys, "platform", "linux")

        def boom(*_a: Any, **_k: Any) -> str:
            raise OSError("no /proc")

        monkeypatch.setattr(Path, "read_text", boom)
        assert runtimes_mod.cpu_flags() == frozenset()
        monkeypatch.setattr(sys, "platform", "darwin")
        assert runtimes_mod.cpu_flags() == frozenset()

    def test_runtime_model_is_synthetic_and_never_in_the_catalog(self) -> None:
        pin = select_runtime("crispasr", "linux-x86_64", frozenset({"avx2"}))
        assert pin is not None
        model = runtime_model(pin)
        assert model.id == pin.id and model.engine == "runtime" and model.unpack
        assert model.name == "CrispASR 0.8.57" and model.languages == ("multi",)
        assert (model.url, model.sha256, model.size_bytes) == (
            pin.url, pin.sha256, pin.size_bytes)
        catalog = load_catalog(user_path=Path("/nonexistent.json"), platform="linux-x86_64")
        assert all(m.engine != "runtime" for m in catalog.models)
        assert catalog.by_id(pin.id) is None

    def test_paths_and_install_check(self, tmp_path: Path) -> None:
        pin = select_runtime("crispasr", "darwin-arm64", frozenset())
        assert pin is not None
        assert runtimes_dir(tmp_path) == tmp_path / "runtimes"
        assert runtime_install_dir(pin, tmp_path) == tmp_path / "runtimes" / pin.id
        exe = runtime_executable(pin, tmp_path)
        assert exe == tmp_path / "runtimes" / pin.id / "crispasr-macos-arm64" / "crispasr"
        assert not runtime_installed(pin, tmp_path)
        exe.parent.mkdir(parents=True)
        exe.write_text("x")
        assert not runtime_installed(pin, tmp_path)  # no sidecar yet
        sidecar_path(runtime_model(pin), tmp_path).write_text('{"file_count": 1}')
        assert runtime_installed(pin, tmp_path)

    def test_runtime_for_model(self, monkeypatch: pytest.MonkeyPatch) -> None:
        catalog = load_catalog(user_path=Path("/nonexistent.json"), platform="darwin-arm64")
        cohere = catalog.by_id(COHERE_IDS[1])
        whisper = catalog.by_id("whisper-large-v3-turbo-ggml-q5")
        assert cohere is not None and whisper is not None
        monkeypatch.setattr(runtimes_mod, "current_platform", lambda: "darwin-arm64")
        pin = runtime_for_model(cohere)
        assert pin is not None and pin.id == "crispasr-0.8.57-macos-arm64"
        assert runtime_for_model(whisper) is None
        monkeypatch.setattr(runtimes_mod, "current_platform", lambda: "linux-arm64")
        assert runtime_for_model(cohere) is None


# -- download and extraction -----------------------------------------------------------


def _tar_gz(members: dict[str, bytes | tuple[str, str]], *, modes: dict[str, int] | None = None
            ) -> bytes:
    """A tar.gz; a tuple value ("sym"|"hard", target) makes a link."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, content in members.items():
            info = tarfile.TarInfo(name)
            if isinstance(content, tuple):
                info.type = tarfile.SYMTYPE if content[0] == "sym" else tarfile.LNKTYPE
                info.linkname = content[1]
                tar.addfile(info)
                continue
            if content == b"<dir>":
                info.type = tarfile.DIRTYPE
                info.mode = 0o755
                tar.addfile(info)
                continue
            info.size = len(content)
            info.mode = (modes or {}).get(name, 0o644)
            tar.addfile(info, io.BytesIO(content))
    return buffer.getvalue()


def _zip(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        for name, content in members.items():
            zf.writestr(name, content)
    return buffer.getvalue()


class _Handler(BaseHTTPRequestHandler):
    routes: dict[str, bytes] = {}

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        body = type(self).routes.get(self.path)
        if body is None:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: Any) -> None:
        pass


@pytest.fixture
def archive_server():
    _Handler.routes = {}
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}", _Handler.routes
    httpd.shutdown()


def _fake_pin(
    url: str, data: bytes, executable: str, *, pin_id: str = "crispasr-test"
) -> RuntimePin:
    return RuntimePin(
        id=pin_id, runtime="crispasr", version="0.0.1", platform="darwin-arm64", requires=(),
        url=url, sha256=hashlib.sha256(data).hexdigest(), size_bytes=len(data),
        executable=executable, license=ModelLicense("MIT", ""),
    )


@pytest.fixture
def manager(qapp, tmp_path: Path):
    mgr = DownloadManager(tmp_path)
    yield mgr
    mgr.shutdown()


def _install(manager: DownloadManager, pin: RuntimePin, qtbot: Any) -> None:
    with qtbot.waitSignal(manager.downloadFinished, timeout=15000):
        assert manager.enqueue(runtime_model(pin))


@pytest.fixture
def patch_pin(monkeypatch: pytest.MonkeyPatch):
    def apply(pin: RuntimePin | None) -> None:
        # Both the downloader's lazy lookups and the model-level helper see this pin.
        monkeypatch.setattr(runtimes_mod, "load_runtime_pins", lambda path=None: (
            (pin,) if pin else ()))
        monkeypatch.setattr(runtimes_mod, "current_platform", lambda: "darwin-arm64")
        monkeypatch.setattr(runtimes_mod, "cpu_flags", lambda: frozenset())

    return apply


class TestRuntimeExtraction:
    @pytest.mark.skipif(sys.platform == "win32", reason="POSIX exec bits")
    def test_tar_gz_keeps_layout_and_sets_the_exec_bit(
        self, manager, archive_server, tmp_path, qtbot, patch_pin
    ) -> None:
        base, routes = archive_server
        data = _tar_gz({
            "rt/": b"<dir>", "rt/crispasr": b"#!/bin/sh\necho hi\n", "rt/lib.so": b"lib",
            "rt/LICENSE": b"MIT",
        }, modes={"rt/crispasr": 0o600})  # not executable in the archive
        routes["/rt.tar.gz"] = data
        pin = _fake_pin(f"{base}/rt.tar.gz", data, "rt/crispasr")
        patch_pin(pin)
        _install(manager, pin, qtbot)
        exe = runtime_executable(pin, tmp_path)
        assert exe.read_bytes().startswith(b"#!/bin/sh")
        assert os.access(exe, os.X_OK)
        assert (exe.parent / "lib.so").read_bytes() == b"lib"
        assert runtime_installed(pin, tmp_path)
        assert is_installed(runtime_model(pin), tmp_path)
        assert model_path(runtime_model(pin), tmp_path) == tmp_path / "runtimes" / pin.id
        assert not (tmp_path / "runtimes" / f"{pin.id}.extracting").exists()
        assert not (tmp_path / f"{pin.id}.part").exists()

    @pytest.mark.skipif(sys.platform == "win32", reason="POSIX exec bits")
    def test_zip_keeps_layout_and_sets_the_exec_bit(
        self, manager, archive_server, tmp_path, qtbot, patch_pin
    ) -> None:
        base, routes = archive_server
        data = _zip({"rt/crispasr.exe": b"MZ", "rt/openblas.dll": b"dll", "rt/LICENSE": b"MIT"})
        routes["/rt.zip"] = data
        pin = _fake_pin(f"{base}/rt.zip", data, "rt/crispasr.exe")
        patch_pin(pin)
        _install(manager, pin, qtbot)
        exe = runtime_executable(pin, tmp_path)
        assert exe.read_bytes() == b"MZ" and os.access(exe, os.X_OK)
        assert (exe.parent / "openblas.dll").read_bytes() == b"dll"

    @pytest.mark.parametrize("evil", ["../escape.txt", "/abs/escape.txt", "rt/../../escape.txt"])
    def test_tar_path_traversal_is_rejected(
        self, manager, archive_server, tmp_path, qtbot, patch_pin, evil
    ) -> None:
        base, routes = archive_server
        data = _tar_gz({"rt/crispasr": b"x", evil: b"pwned"})
        routes["/rt.tar.gz"] = data
        pin = _fake_pin(f"{base}/rt.tar.gz", data, "rt/crispasr")
        patch_pin(pin)
        with qtbot.waitSignal(manager.downloadFailed, timeout=15000) as blocker:
            manager.enqueue(runtime_model(pin))
        assert "unsafe path" in blocker.args[1]
        assert not runtime_installed(pin, tmp_path)
        assert not (tmp_path / "escape.txt").exists()
        assert not (tmp_path.parent / "escape.txt").exists()
        assert not (tmp_path / "runtimes" / pin.id).exists()

    @pytest.mark.parametrize(
        "link", [("sym", "../../outside"), ("sym", "/etc/passwd"), ("hard", "../outside")]
    )
    def test_tar_links_outside_the_target_are_rejected(
        self, manager, archive_server, tmp_path, qtbot, patch_pin, link
    ) -> None:
        base, routes = archive_server
        data = _tar_gz({"rt/crispasr": b"x", "rt/evil": link})
        routes["/rt.tar.gz"] = data
        pin = _fake_pin(f"{base}/rt.tar.gz", data, "rt/crispasr")
        patch_pin(pin)
        with qtbot.waitSignal(manager.downloadFailed, timeout=15000) as blocker:
            manager.enqueue(runtime_model(pin))
        assert "unsafe link" in blocker.args[1]
        assert not runtime_installed(pin, tmp_path)

    def test_zip_path_traversal_is_rejected(
        self, manager, archive_server, tmp_path, qtbot, patch_pin
    ) -> None:
        base, routes = archive_server
        data = _zip({"rt/crispasr.exe": b"MZ", "../escape.txt": b"pwned"})
        routes["/rt.zip"] = data
        pin = _fake_pin(f"{base}/rt.zip", data, "rt/crispasr.exe")
        patch_pin(pin)
        with qtbot.waitSignal(manager.downloadFailed, timeout=15000) as blocker:
            manager.enqueue(runtime_model(pin))
        assert "unsafe path" in blocker.args[1]
        assert not (tmp_path / "escape.txt").exists()

    def test_missing_executable_fails_the_install(
        self, manager, archive_server, tmp_path, qtbot, patch_pin
    ) -> None:
        base, routes = archive_server
        data = _tar_gz({"rt/other": b"x"})
        routes["/rt.tar.gz"] = data
        pin = _fake_pin(f"{base}/rt.tar.gz", data, "rt/crispasr")
        patch_pin(pin)
        with qtbot.waitSignal(manager.downloadFailed, timeout=15000) as blocker:
            manager.enqueue(runtime_model(pin))
        assert "lacks rt/crispasr" in blocker.args[1]
        assert not (tmp_path / "runtimes" / pin.id).exists()


def _cohere_model(url: str, data: bytes) -> CatalogModel:
    return CatalogModel(
        id="cohere-test", name="Cohere Test", engine="cohere", format="gguf-q8_0",
        languages=("en",), tier="small", recommended=False, url=url,
        sha256=hashlib.sha256(data).hexdigest(), size_bytes=len(data),
        license=ModelLicense("Apache-2.0", ""), runtime="crispasr",
        platforms=("darwin-arm64",),
    )


class TestEnqueueWithRuntime:
    @pytest.fixture
    def setup(self, manager, archive_server, patch_pin):
        base, routes = archive_server
        archive = _tar_gz({"rt/crispasr": b"#!/bin/sh\n"})
        weights = b"gguf-weights" * 100
        routes["/rt.tar.gz"] = archive
        routes["/model.gguf"] = weights
        pin = _fake_pin(f"{base}/rt.tar.gz", archive, "rt/crispasr")
        patch_pin(pin)
        model = _cohere_model(f"{base}/model.gguf", weights)
        return manager, pin, model, weights

    def test_runtime_is_queued_before_the_model(self, setup, tmp_path, qtbot) -> None:
        manager, pin, model, _weights = setup
        queued: list[str] = []
        manager.stateChanged.connect(
            lambda mid, state, _d: queued.append(mid) if state == "queued" else None)
        finished: list[str] = []
        manager.downloadFinished.connect(finished.append)
        assert manager.enqueue(model)
        qtbot.waitUntil(lambda: len(finished) == 2, timeout=15000)
        assert queued == [pin.id, model.id]
        assert finished == [pin.id, model.id]
        assert runtime_installed(pin, tmp_path) and is_installed(model, tmp_path)

    def test_installed_runtime_is_not_fetched_again(self, setup, tmp_path, qtbot) -> None:
        manager, pin, model, _weights = setup
        _install(manager, pin, qtbot)
        queued: list[str] = []
        manager.stateChanged.connect(
            lambda mid, state, _d: queued.append(mid) if state == "queued" else None)
        with qtbot.waitSignal(manager.downloadFinished, timeout=15000) as blocker:
            assert manager.enqueue(model)
        assert queued == [model.id] and blocker.args == [model.id]

    def test_installed_gguf_with_missing_runtime_enqueues_only_the_runtime(
        self, setup, tmp_path, qtbot
    ) -> None:
        manager, pin, model, weights = setup
        model_path(model, tmp_path).write_bytes(weights)
        assert is_installed(model, tmp_path)
        queued: list[str] = []
        manager.stateChanged.connect(
            lambda mid, state, _d: queued.append(mid) if state == "queued" else None)
        finished: list[str] = []
        manager.downloadFinished.connect(finished.append)
        assert manager.enqueue(model)
        qtbot.waitUntil(lambda: len(finished) == 2, timeout=15000)
        assert queued == [pin.id]
        assert finished == [pin.id, model.id]  # the row updates when the runtime lands
        assert runtime_installed(pin, tmp_path)

    def test_everything_installed_enqueues_nothing(self, setup, tmp_path, qtbot) -> None:
        manager, pin, model, weights = setup
        _install(manager, pin, qtbot)
        model_path(model, tmp_path).write_bytes(weights)
        assert manager.enqueue(model) is False
        assert manager.pending == ()

    def test_unsupported_platform_fails_with_the_message(
        self, manager, tmp_path, patch_pin, qtbot
    ) -> None:
        patch_pin(None)
        model = _cohere_model("https://example.org/m.gguf", b"x")
        with qtbot.waitSignal(manager.downloadFailed, timeout=3000) as blocker:
            assert manager.enqueue(model) is False
        assert blocker.args == [
            "cohere-test", "Cohere Transcribe 2 is not available on this computer."
        ]
        assert manager.pending == ()

