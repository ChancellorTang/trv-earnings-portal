"""Shared helpers for the two MCP servers."""
from __future__ import annotations

from collections import Counter

from ..config import norm_quarter
from ..taxonomy import TAGS


def quarters_arg(quarters: list[str] | str | None) -> list[str] | None:
    if not quarters:
        return None
    if isinstance(quarters, str):
        quarters = [q for q in quarters.replace(";", ",").split(",") if q.strip()]
    return [norm_quarter(q) for q in quarters]


def hit(r: dict, max_chars: int = 1500) -> dict:
    """Compact result for the model, always with a citation."""
    url = r["url"] + (f"#page={r['page']}" if r.get("page") and r["doc_type"] != "call_transcript_turn" else "")
    out = {"file": r["file"], "type": r["doc_type"], "title": r["title"],
           "quarter": r.get("quarter_label") or None, "date": r.get("date") or None,
           "text": r["text"][:max_chars], "tags": r.get("tags") or [], "url": url}
    if r.get("speaker"):
        out.update(speaker=r["speaker"], speaker_role=r.get("role") or r.get("firm"),
                   section=r.get("section"), turn=f"{r['turn']} of {r['turn_count']}")
    if r["doc_type"] == "call_presentation_page":
        out.update(page=r["page"], presenter=r.get("presenter") or None)
    return {k: v for k, v in out.items() if v not in (None, "", [])}


def tag_summary(rows: list[dict]) -> list[dict]:
    counts = Counter(t for r in rows for t in r.get("tags") or [])
    return [{"tag": t, "description": d, "items": counts.get(t, 0)} for t, d in TAGS.items()]
