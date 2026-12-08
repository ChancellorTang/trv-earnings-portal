"""Earnings-release PDF helpers for the sources card: find the release for a quarter, check that a
highlight's text is on the cited page, locate it, and render the page as a JPEG with highlights.
No MCP server here; trv_ir.servers.transcript_viewer uses these."""
from __future__ import annotations

import base64
import json
import re
from functools import lru_cache
from pathlib import Path

import pymupdf

from ..config import DATA_DIR, norm_quarter

KB = DATA_DIR / "kb" / "earnings_press_releases"
QRE = re.compile(r"\d{4}Q[1-4]")
SCALE = 1.6           # 612pt page -> ~980px wide
JPEG_QUALITY = 80


def _label(q: str) -> str:
    return f"Q{q[-1]} {q[:4]}"


def available() -> list[str]:
    return sorted((p.stem.split("_")[-1] for p in KB.glob("trv_press_release_*.pdf")), reverse=True)


def release(quarter: str) -> tuple[str, Path, dict]:
    q = norm_quarter(quarter)
    path = KB / f"trv_press_release_{q}.pdf"
    if not QRE.fullmatch(q) or not path.exists():
        raise ValueError(f"No earnings release for {quarter}. "
                         f"Available: {', '.join(_label(x) for x in available()) or 'none'}.")
    meta_path = path.with_name(path.name + ".metadata.json")
    meta = json.loads(meta_path.read_text()).get("metadataAttributes", {}) if meta_path.exists() else {}
    return q, path, meta


@lru_cache(maxsize=16)
def _page_texts(path: str, mtime: int) -> tuple[str, ...]:
    with pymupdf.open(path) as doc:
        return tuple(p.get_text("text") for p in doc)


def page_texts(path: Path) -> tuple[str, ...]:
    return _page_texts(str(path), path.stat().st_mtime_ns)


_TRANS = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-",
                        "—": "-", " ": " ", "•": " "})


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.translate(_TRANS)).strip()


def check_excerpt(texts: tuple[str, ...], page: int, excerpt: str) -> str | None:
    """None if the excerpt appears exactly once on the page; otherwise why not."""
    ne = norm(excerpt).strip('"').strip()
    if len(ne.split()) < 3:
        return "under 3 words"
    n = norm(texts[page - 1]).lower().count(ne.lower())
    if n == 1:
        return None
    if n > 1:
        return "appears more than once on the page; use a longer excerpt"
    elsewhere = [i + 1 for i, t in enumerate(texts) if ne.lower() in norm(t).lower()]
    return ("not on this page; found on page " + ", ".join(map(str, elsewhere))) if elsewhere \
        else "not found verbatim in the release"


def locate_rects(path: Path, page_no: int, excerpt: str) -> list[list[float]]:
    """Rectangles (PDF points) covering the excerpt; one per line it spans."""
    ne = norm(excerpt).strip('"').strip()
    with pymupdf.open(path) as doc:
        page = doc[page_no - 1]
        rects = page.search_for(ne) or page.search_for(excerpt.strip())
    return [[round(r.x0, 2), round(r.y0, 2), round(r.x1, 2), round(r.y1, 2)] for r in rects]


def render(path: Path, page_no: int, rects: list[list[float]]) -> dict:
    with pymupdf.open(path) as doc:
        page = doc[page_no - 1]
        for r in rects:
            page.add_highlight_annot(pymupdf.Rect(*r)).update()
        pix = page.get_pixmap(matrix=pymupdf.Matrix(SCALE, SCALE), alpha=False)
        return {"image": base64.b64encode(pix.tobytes("jpeg", jpg_quality=JPEG_QUALITY)).decode(),
                "mime": "image/jpeg", "width": pix.width, "height": pix.height,
                "page_width": page.rect.width, "page_height": page.rect.height}
