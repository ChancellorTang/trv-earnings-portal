"""Paths and settings. Everything resolves from the project folder, so the MCP
servers work no matter which directory Claude Desktop launches them from."""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")


def _path(env: str, default: str) -> Path:
    p = Path(os.getenv(env, default)).expanduser()
    return p if p.is_absolute() else PROJECT_ROOT / p


DATA_DIR = _path("TRV_DATA_DIR", "data")
RAW_DIR = DATA_DIR / "raw"
PARSED_DIR = DATA_DIR / "parsed"
DB_DIR = DATA_DIR / "lancedb"
CACHE_DIR = DATA_DIR / "cache"

# Tagging: Laya decision model via the `laya` Python package (free, local).
# Tags with probability >= TAG_THRESHOLD are kept.
LAYA_CHECKPOINT = os.getenv("LAYA_CHECKPOINT", "convaiinnovations/laya")
TAG_THRESHOLD = float(os.getenv("TAG_THRESHOLD", "0.7"))
# 0 = default window (~450 tokens; longer text is scanned in overlapping windows).
# 8192 with LAYA_CHECKPOINT=multilingual = read each speaker turn / article whole.
LAYA_MAX_LEN = int(os.getenv("LAYA_MAX_LEN", "0") or 0)

# Search embeddings: local, reads up to 8,192 tokens so long speaker turns are embedded whole.
FASTEMBED_MODEL = os.getenv("FASTEMBED_MODEL", "jinaai/jina-embeddings-v2-small-en")

# Rolling window: from this quarter up to the current one (and the newsroom from its first day to today)
TRV_FROM = os.getenv("TRV_FROM", "1Q25")

IR_BASE = "https://investor.travelers.com"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)


def log(*args) -> None:
    """Log to stderr. MCP stdio servers must never write logs to stdout."""
    print(*args, file=sys.stderr, flush=True)


_Q_WORDS = {"first": 1, "second": 2, "third": 3, "fourth": 4}


def norm_quarter(q: str) -> str:
    """'Q1 2025', '1Q25', '2025Q1', '2025-Q1', 'First Quarter 2025' -> '2025Q1'."""
    s = q.strip().lower()
    m = re.search(r"(first|second|third|fourth)\s+quarter\s+(\d{4})", s)
    if m:
        return f"{m.group(2)}Q{_Q_WORDS[m.group(1)]}"
    m = re.search(r"(\d{4})\s*-?\s*q([1-4])", s) or re.search(r"q([1-4])\s*-?\s*(\d{4})", s)
    if m:
        a, b = m.groups()
        return f"{a}Q{b}" if len(a) == 4 else f"{b}Q{a}"
    m = re.search(r"([1-4])q\s*'?(\d{2,4})", s) or re.search(r"q([1-4])\s*'?(\d{2})\b", s)
    if m:
        n, y = m.groups()
        y = y if len(y) == 4 else f"20{y}"
        return f"{y}Q{n}"
    raise ValueError(f"Can't read quarter from {q!r}; try a form like 'Q1 2025'.")


def current_quarter() -> str:
    from datetime import date
    t = date.today()
    return f"{t.year}Q{(t.month - 1) // 3 + 1}"


def quarter_range(start: str, end: str) -> list[str]:
    a = norm_quarter(start)
    b = current_quarter() if end.strip().lower() in ("latest", "now", "current") else norm_quarter(end)
    y, q = int(a[:4]), int(a[-1])
    out = []
    while f"{y}Q{q}" <= b:
        out.append(f"{y}Q{q}")
        q += 1
        if q == 5:
            y, q = y + 1, 1
    return out


def quarter_dates(quarter: str) -> tuple[str, str]:
    y, q = int(quarter[:4]), int(quarter[-1])
    start = f"{y}-{3 * q - 2:02d}-01"
    end = {1: f"{y}-03-31", 2: f"{y}-06-30", 3: f"{y}-09-30", 4: f"{y}-12-31"}[q]
    return start, end
