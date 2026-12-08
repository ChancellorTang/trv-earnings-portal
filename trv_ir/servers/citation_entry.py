"""Launcher for trv-citation-viewer that records startup and any crash to
data/logs/citation-viewer.log (stdout stays clean for MCP stdio)."""
from __future__ import annotations

import datetime
import os
import sys
import traceback
from pathlib import Path

LOG = Path(__file__).resolve().parents[2] / "data" / "logs" / "citation-viewer.log"


def _log(msg: str) -> None:
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as f:
            f.write(f"{datetime.datetime.now().isoformat(timespec='seconds')} {msg}\n")
    except Exception:
        pass
    print(msg, file=sys.stderr, flush=True)


def main() -> None:
    _log(f"start pid={os.getpid()} python={sys.version.split()[0]} exe={sys.executable} cwd={os.getcwd()}")
    try:
        from .citation_viewer import main as run
        run()
        _log("exited normally")
    except BaseException:
        _log("CRASH\n" + traceback.format_exc())
        raise


if __name__ == "__main__":
    main()
