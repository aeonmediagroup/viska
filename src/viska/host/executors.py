"""Bounded, separate GPU and IO workers for the host.

Nothing in the host runs on asyncio's default executor: a call that hangs there
(a keyring read waiting for an unlock prompt did, in 0.7.1) starves every other
``to_thread`` user, including ``/health``. The pools are plain ThreadPoolExecutors
on purpose; their worker internals changed in Python 3.14. A worker stuck at exit
is covered by the headless shutdown timer, which ends the process with os._exit.
"""

from __future__ import annotations

import asyncio
import functools
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any, TypeVar

T = TypeVar("T")

GPU_PREFIX = "viska-gpu"
IO_PREFIX = "viska-io"
_SIZES = {GPU_PREFIX: 2, IO_PREFIX: 4}


class HostExecutor(ThreadPoolExecutor):
    def __init__(self, prefix: str) -> None:
        super().__init__(max_workers=_SIZES[prefix], thread_name_prefix=prefix)
        self.prefix = prefix
        self.closed = False

    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
        self.closed = True
        super().shutdown(wait=wait, cancel_futures=cancel_futures)


_lock = threading.Lock()
GPU = HostExecutor(GPU_PREFIX)
IO = HostExecutor(IO_PREFIX)


def _current(pool: ThreadPoolExecutor) -> ThreadPoolExecutor:
    """The live pool for ``pool``'s role; a stopped host may be started again."""
    global GPU, IO
    prefix = getattr(pool, "prefix", None)
    with _lock:
        if prefix == GPU_PREFIX:
            if GPU.closed:
                GPU = HostExecutor(GPU_PREFIX)
            return GPU
        if prefix == IO_PREFIX:
            if IO.closed:
                IO = HostExecutor(IO_PREFIX)
            return IO
    return pool


async def run(pool: ThreadPoolExecutor, fn: Callable[..., T], *args: Any) -> T:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_current(pool), functools.partial(fn, *args))


def shutdown() -> None:
    with _lock:
        GPU.shutdown(wait=False, cancel_futures=True)
        IO.shutdown(wait=False, cancel_futures=True)
