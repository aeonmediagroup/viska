"""Download manager: serial queue with progress, cancel, Range resume, verify.

One worker thread drains the queue. Interrupted/canceled downloads keep
their `.part` file and resume with an HTTP Range request next time; a
server that ignores Range simply restarts the transfer. Every artifact
is sha256-verified against the catalog pin before it is moved into
place — a mismatch deletes the file and fails loudly.
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import stat
import sys
import tarfile
import threading
import time
import zipfile
from collections import deque
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from pathlib import Path
from typing import Any

import httpx
from PySide6.QtCore import QObject, Signal

from viska.core.models.catalog import CatalogModel
from viska.core.models.registry import (
    is_installed,
    is_runtime_model,
    model_path,
    record_install,
)

log = logging.getLogger("viska.downloads")

CHUNK_BYTES = 256 * 1024
# Windows: antivirus or the search indexer can briefly hold a freshly written folder.
REPLACE_ATTEMPTS = 5
REPLACE_DELAY_SECONDS = 0.5
_pause = time.sleep
TIMEOUT = httpx.Timeout(30.0, connect=15.0)

# Task states (stateChanged payload)
QUEUED = "queued"
PREPARING = "preparing"
DOWNLOADING = "downloading"
VERIFYING = "verifying"
DONE = "done"
FAILED = "failed"
CANCELED = "canceled"


class _Canceled(Exception):
    pass


@dataclass
class _Task:
    model: CatalogModel
    cancel: threading.Event = dataclass_field(default_factory=threading.Event)
    # Models whose rows should also report this task's outcome (an installed
    # GGUF that only waited for its runtime).
    also_finish: list[str] = dataclass_field(default_factory=list)
    # Models that still download their own weights in a separate task: they only hear
    # about this task's failure (so their row can show why the runtime is missing).
    also_fail: list[str] = dataclass_field(default_factory=list)


class DownloadManager(QObject):
    """Signals may be emitted from the worker thread; Qt queues them."""

    # "qint64": catalog sizes exceed 32-bit int; stubs only know type args
    progressChanged = Signal(str, "qint64", "qint64")  # type: ignore[arg-type]
    stateChanged = Signal(str, str, str)  # model_id, state, detail
    downloadFinished = Signal(str)  # model_id
    downloadFailed = Signal(str, str)  # model_id, error

    def __init__(self, dest_dir: Path, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._dir = dest_dir
        self._cv = threading.Condition()
        self._tasks: dict[str, _Task] = {}
        self._queue: deque[str] = deque()
        self._worker: threading.Thread | None = None
        self._worker_starting = False
        self._stop = False

    @property
    def pending(self) -> tuple[str, ...]:
        with self._cv:
            return tuple(self._tasks)

    def enqueue(self, model: CatalogModel) -> bool:
        """Queue a model; a model with a pinned runtime queues its runtime first."""
        if model.runtime == "crispasr":
            return self._enqueue_with_runtime(model)
        return self._enqueue_one(model)

    def _enqueue_with_runtime(self, model: CatalogModel) -> bool:
        from viska.core.runtimes import runtime_for_model, runtime_installed, runtime_model

        pin = runtime_for_model(model)
        if pin is None:
            message = self.tr("Cohere Transcribe 2 is not available on this computer.")
            self.stateChanged.emit(model.id, FAILED, message)
            self.downloadFailed.emit(model.id, message)
            return False
        runtime_ready = runtime_installed(pin, self._dir)
        model_ready = is_installed(model, self._dir)
        queued = False
        if not runtime_ready:
            synthetic = runtime_model(pin)
            if model_ready:
                # Nothing of the model itself to fetch: announce it when the runtime lands.
                queued = self._enqueue_one(synthetic, also_finish=model.id)
            else:
                self._enqueue_one(synthetic, also_fail=model.id)
        if model_ready:
            return queued
        return self._enqueue_one(model)

    def _enqueue_one(
        self, model: CatalogModel, also_finish: str = "", also_fail: str = ""
    ) -> bool:
        worker_to_start: threading.Thread | None = None
        with self._cv:
            if self._stop:
                return False
            existing = self._tasks.get(model.id)
            if existing is not None:
                if also_finish and also_finish not in existing.also_finish:
                    existing.also_finish.append(also_finish)
                    return True
                if also_fail and also_fail not in existing.also_fail:
                    existing.also_fail.append(also_fail)
                return False
            task = _Task(model)
            if also_finish:
                task.also_finish.append(also_finish)
            if also_fail:
                task.also_fail.append(also_fail)
            self._tasks[model.id] = task
            self._queue.append(model.id)
            log.info("enqueued %s (%d bytes from %s)", model.id, model.size_bytes,
                     model.url or "multi-file")
            if self._worker is None or (
                not self._worker.is_alive() and not self._worker_starting
            ):
                self._worker = threading.Thread(
                    target=self._run, name="viska-downloads", daemon=True
                )
                worker_to_start = self._worker
                self._worker_starting = True
            self._cv.notify()
        # Emit QUEUED before the worker can advance the task.  Apart from
        # making the UI state sequence predictable, this prevents a fast
        # local response from skipping the queued state altogether.
        self.stateChanged.emit(model.id, QUEUED, "")
        if worker_to_start is not None:
            with self._cv:
                worker_to_start.start()
                self._worker_starting = False
        return True

    def cancel(self, model_id: str) -> None:
        with self._cv:
            task = self._tasks.get(model_id)
        if task is not None:
            task.cancel.set()

    def shutdown(self) -> None:
        with self._cv:
            self._stop = True
            for task in self._tasks.values():
                task.cancel.set()
            self._cv.notify_all()

    # -- worker side ---------------------------------------------------

    def _run(self) -> None:
        while True:
            with self._cv:
                while not self._queue and not self._stop:
                    self._cv.wait()
                if self._stop:
                    return
                model_id = self._queue.popleft()
                task = self._tasks[model_id]
            if task.cancel.is_set():
                self._finish(model_id, CANCELED, "")
                continue
            try:
                self._download(task)
                self._finish(model_id, DONE, "")
            except _Canceled:
                self._finish(model_id, CANCELED, "")
            except Exception as exc:
                self._finish(model_id, FAILED, str(exc))

    def _finish(self, model_id: str, state: str, detail: str) -> None:
        with self._cv:
            task = self._tasks.pop(model_id, None)
        also = tuple(task.also_finish) if task is not None else ()
        also_fail = tuple(task.also_fail) if task is not None else ()
        if state == FAILED:
            log.error("download %s failed: %s", model_id, detail)
        else:
            log.info("download %s: %s", model_id, state)
        self.stateChanged.emit(model_id, state, detail)
        # A model that only waited for this task shows the same outcome on its row.
        for other in also:
            self.stateChanged.emit(other, state, detail)
        if state == DONE:
            self.downloadFinished.emit(model_id)
            for other in also:
                self.downloadFinished.emit(other)
        elif state == FAILED:
            self.downloadFailed.emit(model_id, detail)
            for other in (*also, *also_fail):
                self.downloadFailed.emit(other, detail)

    def _download(self, task: _Task) -> None:
        model = task.model
        self._dir.mkdir(parents=True, exist_ok=True)
        # A model can comprise many Hugging Face artifacts.  Keep one client
        # for the whole model so redirects and TLS connections can be pooled.
        with httpx.Client(timeout=TIMEOUT, follow_redirects=True) as client:
            if model.files:
                target_dir = model_path(model, self._dir)
                target_dir.mkdir(parents=True, exist_ok=True)
                done_bytes = 0
                for item in model.files:
                    self._fetch_one(
                        task, client, item.url, item.sha256, item.size_bytes,
                        dest=target_dir / item.name,
                        part=target_dir / f"{item.name}.part",
                        progress_base=done_bytes,
                        progress_total=model.size_bytes,
                    )
                    done_bytes += item.size_bytes
                record_install(model, self._dir)
                return

            part = self._dir / f"{model.id}.part"
            final = model_path(model, self._dir)
            if model.unpack:
                self._fetch_one(
                    task, client, model.url, model.sha256, model.size_bytes,
                    dest=part, part=part, progress_base=0, progress_total=model.size_bytes,
                    keep_as_part=True,
                )
                # zip → extract the largest member; tar.bz2 → extract the whole tree.
                if is_runtime_model(model):
                    _extract_runtime(part, final, model.url, _runtime_executable(model))
                elif model.url.endswith((".tar.bz2", ".tbz2", ".tbz")):
                    _extract_tar_bz2(part, final)
                else:
                    _extract_largest(part, final)
                part.unlink(missing_ok=True)
            else:
                self._fetch_one(
                    task, client, model.url, model.sha256, model.size_bytes,
                    dest=final, part=part, progress_base=0, progress_total=model.size_bytes,
                )
            record_install(model, self._dir)

    @staticmethod
    def _check_canceled(task: _Task) -> None:
        if task.cancel.is_set():
            raise _Canceled()

    def _hash_part(self, task: _Task, part: Path, digest: Any) -> int:
        """Hash a resumable part, checking cancellation between disk chunks."""
        received = 0
        with part.open("rb") as fh:
            while chunk := fh.read(CHUNK_BYTES):
                self._check_canceled(task)
                digest.update(chunk)
                received += len(chunk)
        self._check_canceled(task)
        return received

    def _fetch_one(
        self,
        task: _Task,
        client: httpx.Client,
        url: str,
        sha256: str,
        size_bytes: int,
        dest: Path,
        part: Path,
        progress_base: int,
        progress_total: int,
        keep_as_part: bool = False,
        _discarded: bool = False,
    ) -> None:
        """Download one artifact with Range resume + sha256 verify.

        A ``.part`` that already has the full size is verified without any request;
        one that fails the check (or that the server calls unsatisfiable, HTTP 416)
        is thrown away and fetched again from the start, once.
        """
        model_id = task.model.id
        preparing_started = time.monotonic()
        self.stateChanged.emit(model_id, PREPARING, "")
        self._check_canceled(task)
        digest = hashlib.sha256()
        received = self._hash_part(task, part, digest) if part.exists() else 0
        log.info(
            "download %s part preparation completed in %.2fs (%d resume bytes)",
            model_id,
            time.monotonic() - preparing_started,
            received,
        )

        self._check_canceled(task)
        skip_request = False
        restart = False
        if received and received >= size_bytes:
            if received == size_bytes and digest.hexdigest() == sha256:
                log.info("download %s: the .part is already complete", model_id)
                skip_request = True
            else:
                log.warning(
                    "download %s: discarding a .part that fails verification (%d bytes)",
                    model_id, received,
                )
                part.unlink(missing_ok=True)
                digest = hashlib.sha256()
                received = 0
                _discarded = True
        if not skip_request:
            headers = {"Range": f"bytes={received}-"} if received else {}
            request_started = time.monotonic()
            with client.stream("GET", url, headers=headers) as response:
                if response.status_code == 416 and received:
                    # The server says there is nothing beyond what the .part holds.
                    if received == size_bytes and digest.hexdigest() == sha256:
                        skip_request = True
                    elif not _discarded:
                        restart = True
                    else:
                        raise RuntimeError(
                            f"HTTP 416 from {response.url.host or 'unknown host'}"
                        )
                elif response.status_code == 206:
                    mode = "ab"
                elif response.status_code == 200:
                    # Full body (fresh download, or the server ignored Range).
                    mode = "wb"
                    digest = hashlib.sha256()
                    received = 0
                else:
                    raise RuntimeError(
                        f"HTTP {response.status_code} from {response.url.host or 'unknown host'}"
                    )
                if not skip_request and not restart:
                    log.info(
                        "download %s response started in %.2fs from host %s",
                        model_id,
                        time.monotonic() - request_started,
                        response.url.host or "unknown",
                    )
                    self.stateChanged.emit(model_id, DOWNLOADING, "")
                    # A resumed transfer is already determinate before the first new
                    # network chunk reaches us.  This also makes its byte count honest.
                    if received:
                        self.progressChanged.emit(
                            model_id, progress_base + received, progress_total
                        )
                    with part.open(mode) as fh:
                        for chunk in response.iter_bytes(CHUNK_BYTES):
                            self._check_canceled(task)
                            fh.write(chunk)
                            digest.update(chunk)
                            received += len(chunk)
                            self.progressChanged.emit(
                                model_id, progress_base + received, progress_total
                            )

        if restart:
            log.warning("download %s: HTTP 416 for a .part that does not verify; "
                        "restarting from zero", model_id)
            part.unlink(missing_ok=True)
            self._fetch_one(
                task, client, url, sha256, size_bytes, dest, part,
                progress_base, progress_total, keep_as_part, _discarded=True,
            )
            return
        if received != size_bytes:
            raise RuntimeError(
                f"size mismatch: got {received}, expected {size_bytes} (kept .part)"
            )
        self.stateChanged.emit(model_id, VERIFYING, "")
        if digest.hexdigest() != sha256:
            part.unlink(missing_ok=True)
            raise RuntimeError("sha256 mismatch — downloaded file deleted")
        if not keep_as_part and part != dest:
            os.replace(part, dest)


def _replace_with_retry(source: Path, target: Path, *, remove_target: bool = False) -> None:
    """``os.replace``; on Windows a few retries ride out a briefly locked folder."""
    attempts = REPLACE_ATTEMPTS if sys.platform == "win32" else 1
    for attempt in range(1, attempts + 1):
        try:
            if remove_target:
                shutil.rmtree(target, ignore_errors=True)
            os.replace(source, target)
            return
        except OSError:  # PermissionError is a subclass
            if attempt == attempts:
                raise
            log.warning("replace %s failed (attempt %d/%d); retrying", target.name,
                        attempt, attempts)
            _pause(REPLACE_DELAY_SECONDS)


def _extract_largest(archive: Path, dest: Path) -> None:
    """Pull the payload (largest member) out of a zip artifact."""
    with zipfile.ZipFile(archive) as zf:
        members = [m for m in zf.infolist() if not m.is_dir()]
        if not members:
            raise RuntimeError("archive is empty")
        payload = max(members, key=lambda m: m.file_size)
        with zf.open(payload) as src, dest.open("wb") as out:
            while chunk := src.read(CHUNK_BYTES):
                out.write(chunk)


def _extract_tar_bz2(archive: Path, dest: Path) -> None:
    """Extract a tar.bz2 model package into the model directory.

    The top-level archive folder (e.g. `sherpa-onnx-nemotron-...-2026-06-11/`)
    is stripped — the model files land directly in `dest` so the engine can
    find `encoder.int8.onnx` etc. at the model path root.
    """
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive, mode="r:bz2") as tar:
        members = [m for m in tar.getmembers() if m.isfile()]
        if not members:
            raise RuntimeError("tar.bz2 archive is empty")
        # Strip the common top-level directory so files land in dest root.
        top_parts = members[0].name.split("/")
        strip = 1 if len(top_parts) > 1 else 0
        for member in members:
            member.name = "/".join(member.name.split("/")[strip:]) if strip else member.name
            tar.extract(member, dest, filter="data")


def _runtime_executable(model: CatalogModel) -> str:
    from viska.core.runtimes import pin_by_id

    pin = pin_by_id(model.id)
    return pin.executable if pin is not None else ""


def _unsafe_member(name: str, target: Path) -> bool:
    """True for absolute paths, ``..`` components and names that escape ``target``."""
    normalized = name.replace("\\", "/")
    if normalized.startswith("/") or (len(normalized) > 1 and normalized[1] == ":"):
        return True
    if ".." in normalized.split("/"):
        return True
    try:
        (target / normalized).resolve().relative_to(target.resolve())
    except ValueError:
        return True
    return False


def _extract_runtime(archive: Path, dest: Path, url: str, executable: str) -> None:
    """Extract a runtime archive (.tar.gz/.tgz/.zip) into ``dest``, keeping its layout.

    Members with absolute paths, ``..`` components or links pointing outside
    ``dest`` are refused. The tree is built beside ``dest`` and swapped in, so a
    failed extraction never leaves a half-installed runtime. The pinned
    executable gets mode 0755 on POSIX.
    """
    staging = dest.with_name(f"{dest.name}.extracting")
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    try:
        if url.endswith((".tar.gz", ".tgz")):
            _extract_tar_gz_safely(archive, staging)
        elif url.endswith(".zip"):
            _extract_zip_safely(archive, staging)
        else:
            raise RuntimeError("unsupported runtime archive type")
        if executable:
            binary = staging / executable
            if not binary.is_file():
                raise RuntimeError(f"runtime archive lacks {executable}")
            if os.name == "posix":
                binary.chmod(0o755)
        _replace_with_retry(staging, dest, remove_target=True)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def _extract_tar_gz_safely(archive: Path, target: Path) -> None:
    with tarfile.open(archive, mode="r:gz") as tar:
        members = tar.getmembers()
        if not any(m.isfile() for m in members):
            raise RuntimeError("runtime archive is empty")
        for member in members:
            if _unsafe_member(member.name, target):
                raise RuntimeError(f"unsafe path in archive: {member.name}")
            if member.issym() or member.islnk():
                link = member.linkname
                base = "" if member.islnk() else member.name.rpartition("/")[0]
                resolved = f"{base}/{link}" if base else link
                if link.startswith("/") or _unsafe_member(resolved, target):
                    raise RuntimeError(f"unsafe link in archive: {member.name}")
            elif not (member.isfile() or member.isdir()):
                raise RuntimeError(f"unsupported member in archive: {member.name}")
        if hasattr(tarfile, "data_filter"):
            tar.extractall(target, members=members, filter="data")
        else:  # pragma: no cover - Python < 3.11.4
            tar.extractall(target, members=members)  # noqa: S202 - members validated above


def _extract_zip_safely(archive: Path, target: Path) -> None:
    with zipfile.ZipFile(archive) as zf:
        infos = zf.infolist()
        if not any(not i.is_dir() for i in infos):
            raise RuntimeError("runtime archive is empty")
        for info in infos:
            if _unsafe_member(info.filename, target):
                raise RuntimeError(f"unsafe path in archive: {info.filename}")
            if stat.S_ISLNK(info.external_attr >> 16):
                raise RuntimeError(f"links are not allowed in archive: {info.filename}")
        zf.extractall(target)
