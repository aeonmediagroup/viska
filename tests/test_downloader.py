"""S1-5: download manager — full download, resume, verify, cancel, unpack."""

import hashlib
import io
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import viska.core.models.downloader as downloader_mod
from viska.core.models.catalog import CatalogModel, ModelLicense
from viska.core.models.downloader import (
    CANCELED,
    DOWNLOADING,
    PREPARING,
    QUEUED,
    DownloadManager,
)
from viska.core.models.registry import is_installed, model_path

CONTENT = bytes(range(256)) * 1024  # 256 KiB deterministic blob


class RangeHandler(BaseHTTPRequestHandler):
    content = CONTENT
    honor_range = True
    answer_416 = False  # a Range request is "not satisfiable"
    slow = False
    range_requests: list[str] = []
    request_count = 0

    def do_GET(self):  # noqa: N802 — BaseHTTPRequestHandler API
        cls = type(self)
        cls.request_count += 1
        range_header = self.headers.get("Range")
        if range_header:
            cls.range_requests.append(range_header)
            if cls.answer_416:
                self.send_response(416)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
        data = cls.content
        start = 0
        if range_header and cls.honor_range:
            start = int(range_header.split("=")[1].split("-")[0])
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
        else:
            self.send_response(200)
        body = data[start:]
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            if cls.slow:
                for i in range(0, len(body), 4096):
                    self.wfile.write(body[i : i + 4096])
                    self.wfile.flush()
                    time.sleep(0.01)
            else:
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass  # client canceled

    def log_message(self, *args):  # silence test output
        pass


@pytest.fixture
def server():
    RangeHandler.content = CONTENT
    RangeHandler.honor_range = True
    RangeHandler.answer_416 = False
    RangeHandler.slow = False
    RangeHandler.range_requests = []
    RangeHandler.request_count = 0
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), RangeHandler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_port}/model.bin"
    httpd.shutdown()


@pytest.fixture
def manager(qapp, tmp_path):
    mgr = DownloadManager(tmp_path)
    yield mgr
    mgr.shutdown()


def make_model(url: str, content: bytes = CONTENT, *, sha256: str | None = None,
               unpack: bool = False, model_id: str = "test-model") -> CatalogModel:
    return CatalogModel(
        id=model_id,
        name="Test",
        engine="whispercpp",
        format="ggml",
        languages=("sv",),
        tier="tiny",
        recommended=False,
        url=url,
        sha256=sha256 or hashlib.sha256(content).hexdigest(),
        size_bytes=len(content),
        license=ModelLicense("MIT", ""),
        unpack=unpack,
    )


class TestDownload:
    def test_state_order_includes_preparing_before_downloading(
        self, manager, server, qtbot
    ) -> None:
        states: list[str] = []
        manager.stateChanged.connect(lambda _id, state, _detail: states.append(state))
        with qtbot.waitSignal(manager.downloadFinished, timeout=15000):
            manager.enqueue(make_model(server))
        assert states.index(QUEUED) < states.index(PREPARING) < states.index(DOWNLOADING)

    def test_full_download_verifies_and_installs(self, manager, server, tmp_path, qtbot) -> None:
        model = make_model(server)
        with qtbot.waitSignal(manager.downloadFinished, timeout=15000) as blocker:
            assert manager.enqueue(model)
        assert blocker.args == ["test-model"]
        assert model_path(model, tmp_path).read_bytes() == CONTENT
        assert is_installed(model, tmp_path)
        assert not (tmp_path / "test-model.part").exists()

    def test_progress_is_reported(self, manager, server, qtbot) -> None:
        model = make_model(server)
        with qtbot.waitSignal(manager.progressChanged, timeout=15000) as blocker:
            manager.enqueue(model)
        model_id, received, total = blocker.args
        assert model_id == "test-model"
        assert 0 < received <= total == len(CONTENT)

    def test_enqueue_dedupes(self, manager, server) -> None:
        model = make_model(server)
        assert manager.enqueue(model)
        assert not manager.enqueue(model)

    def test_checksum_mismatch_deletes_file(self, manager, server, tmp_path, qtbot) -> None:
        model = make_model(server, sha256="0" * 64)
        with qtbot.waitSignal(manager.downloadFailed, timeout=15000) as blocker:
            manager.enqueue(model)
        assert "sha256" in blocker.args[1]
        assert not model_path(model, tmp_path).exists()
        assert not (tmp_path / "test-model.part").exists()


class TestResume:
    def test_resume_sends_range_and_completes(self, manager, server, tmp_path, qtbot) -> None:
        (tmp_path / "test-model.part").write_bytes(CONTENT[:1000])
        model = make_model(server)
        with qtbot.waitSignal(manager.downloadFinished, timeout=15000):
            manager.enqueue(model)
        assert any(r.startswith("bytes=1000-") for r in RangeHandler.range_requests)
        assert model_path(model, tmp_path).read_bytes() == CONTENT

    def test_resume_reports_existing_bytes_before_new_network_chunks(
        self, manager, server, tmp_path, qtbot
    ) -> None:
        existing = 1000
        (tmp_path / "test-model.part").write_bytes(CONTENT[:existing])
        progress: list[tuple[int, int]] = []
        manager.progressChanged.connect(
            lambda _id, received, total: progress.append((received, total))
        )
        with qtbot.waitSignal(manager.downloadFinished, timeout=15000):
            manager.enqueue(make_model(server))
        assert progress[0] == (existing, len(CONTENT))

    def test_server_ignoring_range_restarts_cleanly(
        self, manager, server, tmp_path, qtbot
    ) -> None:
        RangeHandler.honor_range = False
        (tmp_path / "test-model.part").write_bytes(b"garbage from a previous life")
        model = make_model(server)
        with qtbot.waitSignal(manager.downloadFinished, timeout=15000):
            manager.enqueue(model)
        assert model_path(model, tmp_path).read_bytes() == CONTENT


class TestCompletePart:
    def test_complete_part_with_the_right_hash_installs_without_a_request(
        self, manager, server, tmp_path, qtbot
    ) -> None:
        (tmp_path / "test-model.part").write_bytes(CONTENT)
        model = make_model(server)
        with qtbot.waitSignal(manager.downloadFinished, timeout=15000):
            manager.enqueue(model)
        assert RangeHandler.request_count == 0
        assert model_path(model, tmp_path).read_bytes() == CONTENT
        assert not (tmp_path / "test-model.part").exists()

    def test_complete_part_with_the_wrong_hash_is_fetched_again_once(
        self, manager, server, tmp_path, qtbot
    ) -> None:
        (tmp_path / "test-model.part").write_bytes(bytes(len(CONTENT)))  # right size, wrong data
        model = make_model(server)
        with qtbot.waitSignal(manager.downloadFinished, timeout=15000):
            manager.enqueue(model)
        assert RangeHandler.request_count == 1 and RangeHandler.range_requests == []
        assert model_path(model, tmp_path).read_bytes() == CONTENT

    def test_oversized_part_is_fetched_again(self, manager, server, tmp_path, qtbot) -> None:
        (tmp_path / "test-model.part").write_bytes(CONTENT + b"extra")
        model = make_model(server)
        with qtbot.waitSignal(manager.downloadFinished, timeout=15000):
            manager.enqueue(model)
        assert RangeHandler.request_count == 1 and RangeHandler.range_requests == []
        assert model_path(model, tmp_path).read_bytes() == CONTENT

    def test_a_bad_download_after_the_retry_still_fails(
        self, manager, server, tmp_path, qtbot
    ) -> None:
        (tmp_path / "test-model.part").write_bytes(CONTENT)
        model = make_model(server, sha256="0" * 64)  # nothing can ever match
        with qtbot.waitSignal(manager.downloadFailed, timeout=15000) as blocker:
            manager.enqueue(model)
        assert "sha256" in blocker.args[1]
        assert RangeHandler.request_count == 1  # one fresh download, no loop
        assert not (tmp_path / "test-model.part").exists()

    def test_http_416_for_a_part_that_does_not_verify_restarts_from_zero(
        self, manager, server, tmp_path, qtbot
    ) -> None:
        RangeHandler.answer_416 = True
        (tmp_path / "test-model.part").write_bytes(CONTENT[:1000])
        model = make_model(server)
        with qtbot.waitSignal(manager.downloadFinished, timeout=15000):
            manager.enqueue(model)
        assert RangeHandler.range_requests == ["bytes=1000-"]  # asked once, then started over
        assert RangeHandler.request_count == 2
        assert model_path(model, tmp_path).read_bytes() == CONTENT


class TestReplaceRetry:
    @pytest.fixture
    def pauses(self, monkeypatch) -> list[float]:
        recorded: list[float] = []
        monkeypatch.setattr(downloader_mod, "_pause", recorded.append)
        return recorded

    @staticmethod
    def _flaky(monkeypatch, failures: int, error: type[OSError] = PermissionError) -> list[int]:
        calls: list[int] = []
        real = downloader_mod.os.replace

        def replace(source, target):
            calls.append(1)
            if len(calls) <= failures:
                raise error("locked")
            return real(source, target)

        monkeypatch.setattr(downloader_mod.os, "replace", replace)
        return calls

    def test_windows_retries_five_times_half_a_second_apart(
        self, tmp_path, monkeypatch, pauses
    ) -> None:
        monkeypatch.setattr(downloader_mod.sys, "platform", "win32")
        source, target = tmp_path / "a", tmp_path / "b"
        source.write_text("x")
        calls = self._flaky(monkeypatch, 4)
        downloader_mod._replace_with_retry(source, target)
        assert len(calls) == 5 and pauses == [0.5] * 4
        assert target.read_text() == "x"

    def test_windows_gives_up_after_five_attempts(self, tmp_path, monkeypatch, pauses) -> None:
        monkeypatch.setattr(downloader_mod.sys, "platform", "win32")
        source = tmp_path / "a"
        source.write_text("x")
        calls = self._flaky(monkeypatch, 99, OSError)
        with pytest.raises(OSError, match="locked"):
            downloader_mod._replace_with_retry(source, tmp_path / "b")
        assert len(calls) == 5 and len(pauses) == 4

    def test_other_platforms_try_once(self, tmp_path, monkeypatch, pauses) -> None:
        monkeypatch.setattr(downloader_mod.sys, "platform", "linux")
        source = tmp_path / "a"
        source.write_text("x")
        calls = self._flaky(monkeypatch, 1)
        with pytest.raises(PermissionError):
            downloader_mod._replace_with_retry(source, tmp_path / "b")
        assert len(calls) == 1 and pauses == []

    def test_runtime_install_uses_the_retry(self, tmp_path, monkeypatch, pauses) -> None:
        import tarfile

        archive = tmp_path / "rt.tar.gz"
        payload = tmp_path / "payload"
        payload.write_text("#!/bin/sh\n")
        with tarfile.open(archive, "w:gz") as tar:
            tar.add(payload, arcname="rt/crispasr")
        monkeypatch.setattr(downloader_mod.sys, "platform", "win32")
        calls = self._flaky(monkeypatch, 2)
        dest = tmp_path / "runtimes" / "crispasr-x"
        dest.parent.mkdir()
        downloader_mod._extract_runtime(archive, dest, "https://x/rt.tar.gz", "rt/crispasr")
        assert (dest / "rt" / "crispasr").is_file()
        assert len(calls) == 3 and len(pauses) == 2
        assert not dest.with_name("crispasr-x.extracting").exists()


class TestCancel:
    def test_cancel_during_part_hashing_keeps_part_and_skips_network(
        self, manager, server, tmp_path, qtbot, monkeypatch
    ) -> None:
        existing = CONTENT[:1000]
        (tmp_path / "test-model.part").write_bytes(existing)
        model = make_model(server)
        hashing_started = threading.Event()
        release_hash = threading.Event()
        original_sha256 = hashlib.sha256

        class BlockingDigest:
            def __init__(self) -> None:
                self._digest = original_sha256()

            def update(self, chunk: bytes) -> None:
                hashing_started.set()
                assert release_hash.wait(timeout=5)
                self._digest.update(chunk)

            def hexdigest(self) -> str:
                return self._digest.hexdigest()

        monkeypatch.setattr(downloader_mod.hashlib, "sha256", BlockingDigest)
        with qtbot.waitSignal(
            manager.stateChanged,
            timeout=15000,
            check_params_cb=lambda _mid, state, _detail: state == CANCELED,
        ):
            manager.enqueue(model)
            assert hashing_started.wait(timeout=5)
            manager.cancel(model.id)
            release_hash.set()
        assert (tmp_path / "test-model.part").read_bytes() == existing
        assert RangeHandler.request_count == 0

    def test_cancel_keeps_part_for_resume(self, manager, server, tmp_path, qtbot) -> None:
        # Big enough that the transfer is still in flight when cancel lands.
        big = bytes(range(256)) * 16384  # 4 MiB
        RangeHandler.content = big
        RangeHandler.slow = True
        model = make_model(server, big)
        with qtbot.waitSignal(manager.progressChanged, timeout=15000):
            manager.enqueue(model)
        with qtbot.waitSignal(
            manager.stateChanged,
            timeout=15000,
            check_params_cb=lambda mid, state, detail: state == CANCELED,
        ):
            manager.cancel("test-model")
        assert (tmp_path / "test-model.part").exists()
        assert not model_path(model, tmp_path).exists()


def test_model_download_qml_prepares_and_centers_its_only_cancel_button() -> None:
    qml = Path("src/viska/ui/Main.qml").read_text(encoding="utf-8")
    assert 'return qsTr("Preparing download…")' in qml
    assert qml.count("onClicked: modelsDialog.mc.cancel(modelId)") == 1
    cancel = qml.index("onClicked: modelsDialog.mc.cancel(modelId)")
    status_row = qml.rfind("RowLayout {", 0, cancel)
    progress_bar = qml.index("ProgressBar {", cancel)
    assert status_row < cancel < progress_bar
    assert "Layout.alignment: Qt.AlignVCenter" in qml[status_row:cancel]


class TestUnpack:
    def test_zip_artifact_extracts_payload(self, manager, tmp_path, qtbot) -> None:
        payload = b"ggml-weights" * 1000
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("readme.txt", "hi")
            zf.writestr("model.bin", payload)
        zip_bytes = buf.getvalue()

        RangeHandler.content = zip_bytes
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), RangeHandler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{httpd.server_port}/model.zip"
            model = make_model(url, zip_bytes, unpack=True, model_id="zipped")
            with qtbot.waitSignal(manager.downloadFinished, timeout=15000):
                manager.enqueue(model)
            final = model_path(model, tmp_path)
            assert final == tmp_path / "zipped.bin"
            assert final.read_bytes() == payload
            assert is_installed(model, tmp_path)
        finally:
            httpd.shutdown()


def test_model_path_suffix_rules(tmp_path: Path) -> None:
    plain = make_model("https://x/m.bin")
    zipped = make_model("https://x/m.zip", unpack=True)
    assert model_path(plain, tmp_path).suffix == ".bin"
    assert model_path(zipped, tmp_path).suffix == ".bin"


class TestMultiFileDownload:
    def test_all_files_fetched_and_verified(self, manager, tmp_path, qtbot) -> None:
        import hashlib as h

        from viska.core.models.catalog import CatalogFile, CatalogModel, ModelLicense

        payloads = {"model.bin": b"weights" * 100, "config.json": b"{}"}
        RangeHandler.content = b""  # unused; per-path serving below

        class MultiHandler(RangeHandler):
            def do_GET(self):  # noqa: N802
                name = self.path.rsplit("/", 1)[-1]
                body = payloads[name]
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), MultiHandler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{httpd.server_port}"
        try:
            model = CatalogModel(
                id="multi", name="Multi", engine="fasterwhisper", format="ct2",
                languages=("sv",), tier="tiny", recommended=False,
                url=base, sha256="", size_bytes=sum(len(v) for v in payloads.values()),
                license=ModelLicense("MIT", ""),
                files=tuple(
                    CatalogFile(n, f"{base}/{n}", h.sha256(v).hexdigest(), len(v))
                    for n, v in payloads.items()
                ),
            )
            with qtbot.waitSignal(manager.downloadFinished, timeout=15000):
                manager.enqueue(model)
            target = model_path(model, tmp_path)
            assert (target / "model.bin").read_bytes() == payloads["model.bin"]
            assert (target / "config.json").read_bytes() == payloads["config.json"]
            assert is_installed(model, tmp_path)
        finally:
            httpd.shutdown()
