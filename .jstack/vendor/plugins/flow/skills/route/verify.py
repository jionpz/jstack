"""Compatibility shim for contract.py and config.py (removed after T3)."""
from __future__ import annotations

import sys
from pathlib import Path

_ROUTE_DIR = str(Path(__file__).resolve().parent)
if _ROUTE_DIR not in sys.path:
    sys.path.insert(0, _ROUTE_DIR)

from config import verify_settings as settings  # noqa: E402,F401
from contract import NO_COMMAND, PENDING, STOP_WAIT_SECONDS, run_command, tree  # noqa: E402,F401

if __name__ == "__main__":
    import contract  # noqa: E402
    argv = sys.argv[1:]
    if argv[:1] == ["tree"]:
        raise SystemExit(contract.main(argv))
    raise SystemExit(contract.main(["verify", *argv]))
