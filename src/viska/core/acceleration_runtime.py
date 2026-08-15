"""Machine-readable local accelerator diagnostics for the Debian helper."""

from __future__ import annotations

import json
import sys
from dataclasses import asdict

from viska.core.cuda_runtime import probe_cuda_runtime
from viska.core.gpu import detect_acceleration


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if any(arg not in ("--json", "--require-cuda") for arg in args):
        print(
            "usage: python -m viska.core.acceleration_runtime [--json] [--require-cuda]",
            file=sys.stderr,
        )
        return 2
    detect_acceleration.cache_clear()
    payload = {
        "accelerator": asdict(detect_acceleration()),
        "cuda": probe_cuda_runtime().as_dict(),
    }
    print(json.dumps(payload, sort_keys=True))
    return 0 if "--require-cuda" not in args or payload["cuda"]["state"] == "ready" else 1


if __name__ == "__main__":
    raise SystemExit(main())
