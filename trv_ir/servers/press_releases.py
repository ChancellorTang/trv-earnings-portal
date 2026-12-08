"""Press Release MCP TRV: newsroom press releases (one .txt each) and quarterly earnings press
releases (PDF), served from data/kb/press_releases + data/kb/earnings_press_releases."""
from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from ..config import norm_quarter
from ..kbstore import store, where
from .common import hit, tag_summary

mcp = FastMCP(
    "Press Release MCP TRV",
    instructions=(
        "Travelers (NYSE: TRV) newsroom press releases, each tagged by topic, and the quarterly earnings press "
        "releases (searchable, not tagged). Use search_press_releases for questions, list_press_releases to "
        "browse by date or tag, get_press_release for full text, get_earnings_release for a quarter's results. "
        "Always cite date and URL."
    ),
)
S = lambda: store("press")  # noqa: E731
PR, ER = "press_release", "earnings_press_release"


def _card(r: dict) -> dict:
    return {"id": r["file"].removesuffix(".txt").split(".pdf")[0], "date": r["date"] or None, "title": r["title"],
            "type": r["doc_type"], "quarter": r["quarter_label"] or None, "tags": r["tags"], "url": r["url"]}


@mcp.tool()
def search_press_releases(query: str, date_from: str | None = None, date_to: str | None = None,
                          tags: list[str] | None = None, include_earnings_releases: bool = True,
                          limit: int = 8) -> list[dict]:
    """Search press releases by meaning and keywords. date_from/date_to: YYYY-MM-DD.
    tags: topic tags (see list_tags). include_earnings_releases: also search quarterly results releases."""
    filt = where(date_from=date_from, date_to=date_to, doc_type=None if include_earnings_releases else PR)
    res = S().search(query, filt, tags=tags, limit=min(max(limit, 1), 25))
    return [hit(r) for r in res] or [{"note": "Nothing matched. Try broader words or list_press_releases."}]


@mcp.tool()
def list_press_releases(date_from: str | None = None, date_to: str | None = None, tag: str | None = None,
                        limit: int = 50) -> list[dict]:
    """Browse newsroom press releases newest first, optionally by date range (YYYY-MM-DD) and one tag."""
    rows = S().rows(where(doc_type=PR, date_from=date_from, date_to=date_to))
    if tag:
        rows = [r for r in rows if tag.lower() in [t.lower() for t in r["tags"]]]
    rows.sort(key=lambda r: r["date"], reverse=True)
    return [_card(r) for r in rows[:limit]] or [{"note": "No releases match."}]


@mcp.tool()
def get_press_release(id_or_title: str) -> dict:
    """Full text of one press release, by id (e.g. 'pr-3968') or part of its title."""
    rows = S().rows(where(doc_type=PR))
    s = id_or_title.lower().strip()
    r = next((r for r in rows if r["file"].lower() == f"{s}.txt"), None) or \
        next((r for r in sorted(rows, key=lambda r: r["date"], reverse=True) if s in r["title"].lower()), None)
    if not r:
        return {"error": f"No press release matching {id_or_title!r}."}
    return {**_card(r), "text": r["text"]}


@mcp.tool()
def get_earnings_release(quarter: str, max_chars: int = 40000) -> dict:
    """Text of the quarterly earnings press release (PDF) for a quarter like 'Q3 2026', page by page."""
    qq = norm_quarter(quarter)
    rows = sorted(S().rows(where(doc_type=ER, quarter_label=qq)), key=lambda r: r["part"])
    if not rows:
        return {"error": f"No earnings release for {qq}."}
    text = "\n\n".join(f"[p.{r['part'] + 1}] {r['text']}" for r in rows)
    return {**_card(rows[0]), "pages": len(rows), "truncated": len(text) > max_chars, "text": text[:max_chars]}


@mcp.tool()
def list_tags() -> list[dict]:
    """Topic tags you can filter on, with how many press releases carry each."""
    return tag_summary(S().rows(where(doc_type=PR)))


def main():
    mcp.run()


if __name__ == "__main__":
    main()
