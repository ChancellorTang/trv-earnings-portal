"""Earnings Call MCP TRV: call transcripts (one file per speaker turn) and presentation slides
(one PDF per page), served from data/kb/transcripts + data/kb/presentations."""
from __future__ import annotations

from typing import Literal

from mcp.server.fastmcp import FastMCP

from ..config import norm_quarter
from ..kbstore import store, where
from .common import hit, quarters_arg, tag_summary

mcp = FastMCP(
    "Earnings Call MCP TRV",
    instructions=(
        "Travelers (NYSE: TRV) quarterly earnings calls: every speaker turn (management prepared remarks and "
        "analyst Q&A) and every presentation slide, each slide linked to the executive who presented it. "
        "Use search_calls for what was said or shown; get_transcript / get_slides for whole documents; "
        "get_slide_presenters to see who covered which slides. Quarters can be written like 'Q2 2025'. "
        "Always cite quarter, speaker or slide page, and URL."
    ),
)
S = lambda: store("calls")  # noqa: E731
TURN, SLIDE = "call_transcript_turn", "call_presentation_page"


@mcp.tool()
def list_calls() -> list[dict]:
    """Every call in the knowledge base, newest first: turn and slide counts, speakers, links."""
    out: dict[str, dict] = {}
    for r in S().rows():
        q = out.setdefault(r["quarter_label"], {"quarter": r["quarter_label"], "turns": 0, "slides": 0,
                                                "management": set(), "analysts": set(), "links": {}})
        if r["doc_type"] == TURN:
            q["turns"] += 1
            q["links"]["transcript"] = r["url"]
            (q["management"] if r["speaker_type"] == "management" else q["analysts"]).add(
                r["speaker"] if r["speaker_type"] == "management" or not r["firm"] else f"{r['speaker']} ({r['firm']})")
        else:
            q["slides"] += 1
            q["links"]["presentation"] = r["url"]
    return [{**v, "management": sorted(v["management"]), "analysts": sorted(v["analysts"])}
            for _, v in sorted(out.items(), reverse=True)]


@mcp.tool()
def search_calls(
    query: str,
    quarters: list[str] | None = None,
    document: Literal["transcript", "presentation"] | None = None,
    section: Literal["prepared_remarks", "qa"] | None = None,
    speaker_type: Literal["management", "analyst"] | None = None,
    person: str | None = None,
    tags: list[str] | None = None,
    limit: int = 8,
) -> list[dict]:
    """Search what was said (speaker turns) and shown (slides), by meaning and keywords.

    quarters: e.g. ["Q1 2025", "Q2 2025"]. document: only "transcript" or "presentation".
    section: "prepared_remarks" or "qa" (transcripts). speaker_type: "management" or "analyst".
    person: part of a name or firm; matches speakers, analysts' firms and slide presenters
    (e.g. "Frey" also finds the slides Dan Frey presented). tags: topic tags (see list_tags).
    """
    sec = {"prepared_remarks": "Prepared remarks", "qa": "Q&A"}.get(section or "")
    dt = {"transcript": TURN, "presentation": SLIDE}.get(document or "")
    filt = where(quarter_label=quarters_arg(quarters), doc_type=dt, section=sec, speaker_type=speaker_type)
    res = S().search(query, filt, tags=tags, limit=min(max(limit, 1), 25), person=person)
    return [hit(r) for r in res] or [{"note": "Nothing matched. Try broader words or fewer filters."}]


@mcp.tool()
def compare_quarters(topic: str, quarters: list[str], per_quarter: int = 3) -> dict:
    """What was said or shown about one topic in each of several quarters, side by side."""
    return {q: [hit(r, 900) for r in S().search(topic, where(quarter_label=q), limit=per_quarter)]
            or [{"note": "Nothing found."}] for q in quarters_arg(quarters) or []}


@mcp.tool()
def get_transcript(quarter: str, section: Literal["prepared_remarks", "qa"] | None = None,
                   person: str | None = None, max_chars: int = 60000) -> dict:
    """A call transcript as ordered speaker turns (operator lines omitted). Optionally only prepared
    remarks or Q&A, or only one person's turns (part of name or firm)."""
    qq = norm_quarter(quarter)
    sec = {"prepared_remarks": "Prepared remarks", "qa": "Q&A"}.get(section or "")
    rows = sorted(S().rows(where(quarter_label=qq, doc_type=TURN, section=sec)), key=lambda r: r["turn"])
    if person:
        p = person.lower()
        rows = [r for r in rows if p in r["speaker"].lower() or p in r["firm"].lower()]
    if not rows:
        return {"error": f"No transcript turns for {qq}. Use list_calls to see what's available."}
    parts, used = [], 0
    for r in rows:
        line = f"[{r['turn']}] {r['speaker']} ({r['role'] or r['firm']}): {r['text']}"
        if used + len(line) > max_chars:
            break
        parts.append(line)
        used += len(line)
    return {"quarter": qq, "url": rows[0]["url"], "turns": f"{len(parts)} of {rows[0]['turn_count']}",
            "truncated": len(parts) < len(rows), "transcript": "\n\n".join(parts)}


@mcp.tool()
def get_slides(quarter: str, page: int | None = None, presenter: str | None = None) -> dict:
    """Presentation slides for a quarter with their text and presenter. Optionally one page, or only
    the slides one executive presented (part of name)."""
    qq = norm_quarter(quarter)
    rows = sorted(S().rows(where(quarter_label=qq, doc_type=SLIDE, page=page)), key=lambda r: r["page"])
    if presenter:
        rows = [r for r in rows if presenter.lower() in r["presenter"].lower()]
    if not rows:
        return {"error": f"No slides for {qq}" + (f" page {page}" if page else "")}
    return {"quarter": qq, "url": rows[0]["url"],
            "slides": [{"page": r["page"], "title": r["slide_title"], "presenter": r["presenter"] or None,
                        "tags": r["tags"], "file": r["file"], "text": r["text"][:3000]} for r in rows]}


@mcp.tool()
def get_slide_presenters(quarter: str) -> dict:
    """Who presented which slides on a call (inferred by matching each slide's figures and topics to
    what each executive said, keeping the speaking order). Unassigned slides are cover/appendix."""
    qq = norm_quarter(quarter)
    rows = sorted(S().rows(where(quarter_label=qq, doc_type=SLIDE)), key=lambda r: r["page"])
    if not rows:
        return {"error": f"No slides for {qq}."}
    by: dict[str, dict] = {}
    for r in rows:
        if r["presenter"]:
            e = by.setdefault(r["presenter"], {"presenter": r["presenter"], "role": r["presenter_role"], "pages": []})
            e["pages"].append({"page": r["page"], "title": r["slide_title"]})
    return {"quarter": qq, "presenters": list(by.values()),
            "not_presented": [r["page"] for r in rows if not r["presenter"]]}


@mcp.tool()
def list_speakers(quarter: str | None = None) -> list[dict]:
    """Everyone who spoke (management with titles, analysts with firms), optionally for one quarter."""
    rows = S().rows(where(doc_type=TURN, quarter_label=norm_quarter(quarter) if quarter else None))
    out: dict[str, dict] = {}
    for r in rows:
        e = out.setdefault(r["speaker"], {"name": r["speaker"], "type": r["speaker_type"],
                                          "role": r["role"], "firm": r["firm"], "quarters": set()})
        e["quarters"].add(r["quarter_label"])
    return sorted(({**e, "quarters": sorted(e["quarters"])} for e in out.values()),
                  key=lambda e: (e["type"] != "management", e["name"]))


@mcp.tool()
def list_tags() -> list[dict]:
    """Topic tags you can filter on, with how many turns and slides carry each."""
    return tag_summary(S().rows())


def main():
    mcp.run()


if __name__ == "__main__":
    main()
