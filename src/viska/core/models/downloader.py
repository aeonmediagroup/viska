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
import tarfile
import threading
import zipfile
from collections import deque
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from pathlib import Path

import httpx
from PySide6.QtCore import QObject, Signal

from viska.core.models.catalog import CatalogModel
from viska.core.models.registry import model_path, record_install

log = logging.getLogger("viska.downloads")

CHUNK_BYTES = 256 * 1024
TIMEOUT = httpx.Timeout(30.0, connect=15.0)

# Task states (stateChanged payload)
QUEUED = "queued"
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
        self._stop = False

    @property
    def pending(self) -> tuple[str, ...]:
        with self._cv:
            return tuple(self._tasks)

    def enqueue(self, model: CatalogModel) -> bool:
        with self._cv:
            if self._stop or model.id in self._tasks:
                return False
            self._tasks[model.id] = _Task(model)
            self._queue.append(model.id)
            log.info("enqueued %s (%d bytes from %s)", model.id, model.size_bytes,
                     model.url or "multi-file")
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(
                    target=self._run, name="viska-downloads", daemon=True
                )
                self._worker.start()
            self._cv.notify()
        self.stateChanged.emit(model.id, QUEUED, "")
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
            self._tasks.pop(model_id, None)
        if state == FAILED:
            log.error("download %s failed: %s", model_id, detail)
        else:
            log.info("download %s: %s", model_id, state)
        self.stateChanged.emit(model_id, state, detail)
        if state == DONE:
            self.downloadFinished.emit(model_id)
        elif state == FAILED:
            self.downloadFailed.emit(model_id, detail)

    def _download(self, task: _Task) -> None:
        model = task.model
        self._dir.mkdir(parents=True, exist_ok=True)
        self.stateChanged.emit(model.id, DOWNLOADING, "")

        if model.files:
            target_dir = model_path(model, self._dir)
            target_dir.mkdir(parents=True, exist_ok=True)
            done_bytes = 0
            for item in model.files:
                self._fetch_one(
                    task, item.url, item.sha256, item.size_bytes,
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
                task, model.url, model.sha256, model.size_bytes,
                dest=part, part=part, progress_base=0, progress_total=model.size_bytes,
                keep_as_part=True,
            )
            # zip → extract the largest member; tar.bz2 → extract the whole tree.
            if model.url.endswith((".tar.bz2", ".tbz2", ".tbz")):
                _extract_tar_bz2(part, final)
            else:
                _extract_largest(part, final)
            part.unlink(missing_ok=True)
        else:
            self._fetch_one(
                task, model.url, model.sha256, model.size_bytes,
                dest=final, part=part, progress_base=0, progress_total=model.size_bytes,
            )
        record_install(model, self._dir)

    def _fetch_one(
        self,
        task: _Task,
        url: str,
        sha256: str,
        size_bytes: int,
        dest: Path,
        part: Path,
        progress_base: int,
        progress_total: int,
        keep_as_part: bool = False,
    ) -> None:
        """Download one artifact with Range resume + sha256 verify."""
        model_id = task.model.id
        digest = hashlib.sha256()
        received = 0
        if part.exists():
            with part.open("rb") as fh:
                while chunk := fh.read(CHUNK_BYTES):
                    digest.update(chunk)
                    received += len(chunk)

        headers = {"Range": f"bytes={received}-"} if received else {}
        with httpx.stream(
            "GET", url, headers=headers, timeout=TIMEOUT, follow_redirects=True
        ) as response:
            if response.status_code == 206:
                mode = "ab"
            elif response.status_code == 200:
                # Full body (fresh download, or the server ignored Range).
                mode = "wb"
                digest = hashlib.sha256()
                received = 0
            else:
                raise RuntimeError(f"HTTP {response.status_code} from {url}")
            with part.open(mode) as fh:
                for chunk in response.iter_bytes(CHUNK_BYTES):
                    if task.cancel.is_set():
                        raise _Canceled()  # .part is kept for a later resume
                    fh.write(chunk)
                    digest.update(chunk)
                    received += len(chunk)
                    self.progressChanged.emit(
                        model_id, progress_base + received, progress_total
                    )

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
