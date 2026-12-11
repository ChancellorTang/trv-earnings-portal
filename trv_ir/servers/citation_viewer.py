"""TRV Citation Viewer: clickable footnote links that open the evidence inside Claude.

Claude researches with trv-earnings-calls / trv-press-releases, then calls `cite_sources` once with
every source behind the answer, in footnote order. Each source is a call speaker turn (quarter + turn)
or an earnings-release page (quarter + page), with optional verbatim `highlight` text. The tool checks
each source and returns one link per footnote:

    <BASE>/c/<set>/<n>

BASE is TRV_CITATION_BASE_URL (an https:// address, e.g. a Cloudflare / Tailscale tunnel or a hosted
copy), else http://127.0.0.1:<port>. Tested 2026-12-03: Claude Desktop opens public https:// links from
the answer text in its built-in browser pane, but sends http://127.0.0.1 links to the default browser.

Each evidence page shows numbered tabs [1] [2] [3] for every source in the answer (arrow keys too);
a call turn = the analyst question it answers + the cited turn in full with highlights, prev/next turn,
whole exchange; a release page = the actual PDF page with highlights drawn in place, prev/next page.

Sets are saved to data/citation_sets/<set>.json, so links survive restarts and any running copy can
serve them. Pages listen on 127.0.0.1 only; a tunnel forwards public traffic to them.
Reads data/kb; writes only data/citation_sets. History: version_history/chats/03 and 04.

Commands: trv-citation-viewer (MCP server + pages), trv-citation-pages (pages only, for tunnels/tests).
"""
from __future__ import annotations

import base64
import hashlib
import html
import json
import os
import re
import threading
import time
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Annotated
from urllib.parse import parse_qs, quote, urlparse

import pymupdf
from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult, TextContent
from pydantic import BaseModel, Field

from ..config import DATA_DIR, log, norm_quarter
from . import release_pages as rp

KB = DATA_DIR / "kb" / "transcripts"
SETS = DATA_DIR / "citation_sets"
HOST = "127.0.0.1"
PORT = int(os.getenv("TRV_CITATION_PORT", "8765"))
QRE = re.compile(r"\d{4}Q[1-4]")
SET_RE = re.compile(r"[0-9a-f]{10}")


VIEW_URI = "ui://trv-citations/viewer.html"
APP_HTML = Path(__file__).with_name("citation_app.html")
# How footnotes in Claude's answer text link to sources (the MCP App viewer shows them either way):
#   ui   - ui://trv-citations/viewer.html?set=..&n=..  (experiment: does the host make ui:// links clickable?)
#   none - plain [n] footnotes; the viewer above the answer is the only way in. Nothing to host.
#   web  - the old hosted pages: http(s) links served on 127.0.0.1:8765 (+ a tunnel), as on main.
LINK_MODE = (os.getenv("TRV_FOOTNOTE_LINKS") or "ui").strip().lower()


def base_url() -> str:
    """Public base for links, read on every call so a new tunnel address only needs .env + restart."""
    return (os.getenv("TRV_CITATION_BASE_URL") or f"http://{HOST}:{PORT}").rstrip("/")


mcp = FastMCP(
    "TRV Citation Viewer",
    instructions=(
        "Clickable sources for Travelers earnings answers. After research, call cite_sources once with every "
        "source (call speaker turns from search_calls / get_transcript; earnings-release pages = the N in [p.N] "
        "from get_earnings_release) in footnote order. It opens the TRV citation viewer in the chat. Then write "
        "the answer as your final message, with footnotes written exactly as cite_sources says."
    ),
)


# ---------------------------------------------------------------- transcript data

def _label(q: str) -> str:
    """'2026Q3' -> 'Q3 2026'."""
    return f"Q{q[-1]} {q[:4]}"


def _signature(q: str) -> tuple:
    files = sorted(KB.glob(f"trv_call_transcript_{q}_turn_*.txt"))
    return tuple((f.name, f.stat().st_mtime_ns) for f in files)


@lru_cache(maxsize=32)
def _load(q: str, _sig: tuple) -> list[dict]:
    turns = []
    for name, _ in _sig:
        f = KB / name
        meta_path = f.with_name(f.name + ".metadata.json")
        if not meta_path.exists():
            continue
        m = json.loads(meta_path.read_text()).get("metadataAttributes", {})
        raw = f.read_text()
        body = raw.partition("\n\n---\n\n")[2] if "\n\n---\n\n" in raw else raw
        turns.append({
            "turn": int(m["turn"]), "turn_count": int(m.get("turn_count") or 0),
            "speaker": m.get("speaker", ""), "speaker_type": m.get("speaker_type", ""),
            "role": m.get("role", ""), "firm": m.get("firm", ""), "section": m.get("section", ""),
            "url": m.get("url", ""), "text": body.strip(),
        })
    turns.sort(key=lambda t: t["turn"])
    # Upstream parse quirk (122 turns): an analyst's follow-ups can carry speaker_type "management" and
    # firm "Travelers" while role is still "Analyst". Trust the role; borrow the analyst's firm.
    firms = {t["speaker"]: t["firm"] for t in turns if t["speaker_type"] == "analyst" and t["firm"]}
    for t in turns:
        if t["role"].strip().lower() == "analyst" and t["speaker_type"] != "analyst":
            t["speaker_type"], t["firm"] = "analyst", firms.get(t["speaker"], "")
    return turns


def available() -> list[str]:
    return sorted({p.name.split("_")[3] for p in KB.glob("trv_call_transcript_*_turn_*.txt")}, reverse=True)


def transcript(quarter: str) -> tuple[str, list[dict]]:
    try:
        q = norm_quarter(quarter)
    except ValueError:
        q = quarter
    turns = _load(q, _signature(q)) if QRE.fullmatch(q) else []
    if not turns:
        name = _label(q) if QRE.fullmatch(q) else quarter
        raise ValueError(f"No transcript for {name}. "
                         f"Available: {', '.join(_label(x) for x in available()) or 'none'}.")
    return q, turns


def exchanges(turns: list[dict]) -> list[dict]:
    """Q&A exchanges: an analyst's question(s) plus the answers until a different analyst speaks."""
    out, cur = [], None
    for t in turns:
        if t["section"] != "Q&A":
            continue
        if t["speaker_type"] == "analyst" and (cur is None or cur["analyst"] != t["speaker"]):
            cur = {"n": len(out) + 1, "analyst": t["speaker"], "firm": t["firm"], "turns": []}
            out.append(cur)
        if cur is not None:
            cur["turns"].append(t["turn"])
    return out


def affiliation(t: dict) -> str:
    a = t["role"] if t["speaker_type"] == "management" else t["firm"]
    return "" if a == "Travelers" else a


_TRANS = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-",
                        "—": "-", " ": " "})


def _normalize(s: str) -> tuple[str, list[int]]:
    """Unify quotes/dashes and collapse whitespace; keep a map back to original offsets."""
    chars, index, prev_space = [], [], False
    for i, ch in enumerate(s.translate(_TRANS)):
        if ch.isspace():
            if prev_space:
                continue
            ch, prev_space = " ", True
        else:
            prev_space = False
        chars.append(ch)
        index.append(i)
    return "".join(chars), index


def locate(text: str, excerpt: str) -> tuple[int, int] | str:
    """[start, end) of the excerpt in the original text, or why it can't be highlighted."""
    ne = _normalize(excerpt.strip())[0].strip().strip('"').strip()
    if len(ne.split()) < 3:
        return "under 3 words"
    nt, index = _normalize(text)
    hits = [m.start() for m in re.finditer(re.escape(ne), nt)] or \
           [m.start() for m in re.finditer(re.escape(ne), nt, re.IGNORECASE)]
    if not hits:
        return "not found verbatim in the turn"
    if len(hits) > 1:
        return "appears more than once; use a longer excerpt"
    return index[hits[0]], index[hits[0] + len(ne) - 1] + 1


# ---------------------------------------------------------------- citation sets

class Source(BaseModel):
    quarter: str = Field(description="Quarter, e.g. 'Q3 2026' or '2026Q3'.")
    turn: int | None = Field(default=None, ge=1, description=(
        "For a call source: the speaker turn number from search_calls / get_transcript."))
    page: int | None = Field(default=None, ge=1, description=(
        "For an earnings-release source: the physical PDF page, the N in [p.N] from get_earnings_release."))
    label: str | None = Field(default=None, max_length=80,
                              description="2–6 words on what this source supports, e.g. 'PYD across lines'. Shown on its tab.")
    highlight: list[str] | None = Field(default=None, max_length=4, description=(
        "Exact text to highlight, copied verbatim. Call turn: the sentence(s) your point rests on; required for "
        "prepared-remarks turns, optional in Q&A. Release page: required, 1–4 sentences, bullets or headings from "
        "that page (in tables, a row label or short phrase, not a whole row)."))


def _turn_item(n: int, src: Source, seen: dict, problems: list, notes: list) -> dict | None:
    try:
        q, turns = transcript(src.quarter)
    except ValueError as e:
        problems.append(f"[{n}] {e}")
        return None
    t = {x["turn"]: x for x in turns}.get(src.turn)
    if t is None:
        problems.append(f"[{n}] {_label(q)} call has no turn {src.turn} (turns run {turns[0]['turn']}–{turns[-1]['turn']})")
        return None
    key = ("turn", q, t["turn"])
    if key in seen:
        problems.append(f"[{n}] is the same turn as [{seen[key]}]; reuse that number")
        return None
    seen[key] = n
    kept = []
    for text in src.highlight or []:
        span = locate(t["text"], text)
        if isinstance(span, str):
            notes.append(f"[{n}] highlight not shown ({span}): \"{text[:80]}\"")
        else:
            kept.append(text)
    if t["section"] != "Q&A" and not kept:
        notes.append(f"[{n}] is a prepared-remarks turn with no highlight; pass `highlight` with the exact sentence(s)")
    ex = next((e for e in exchanges(turns) if t["turn"] in e["turns"]), None)
    aff = affiliation(t)
    where = (f"Q&A exchange {ex['n']}, asked by {ex['analyst']}" if ex
             else ("Q&A" if t["section"] == "Q&A" else "Prepared remarks"))
    return {"kind": "turn", "n": n, "quarter": q, "turn": t["turn"], "label": src.label, "highlight": kept,
            "_line": f"{_label(q)} call, turn {t['turn']}: {t['speaker']}" + (f" ({aff})" if aff else "")
                     + f". {where}" + (f". {len(kept)} passage(s) highlighted" if kept else "")}


def _page_item(n: int, src: Source, seen: dict, problems: list, notes: list) -> dict | None:
    try:
        q, path, meta = rp.release(src.quarter)
    except ValueError as e:
        problems.append(f"[{n}] {e}")
        return None
    texts = rp.page_texts(path)
    if not 1 <= src.page <= len(texts):
        problems.append(f"[{n}] {_label(q)} release has pages 1–{len(texts)}, not {src.page}")
        return None
    key = ("page", q, src.page)
    if key in seen:
        problems.append(f"[{n}] is the same release page as [{seen[key]}]; reuse that number")
        return None
    seen[key] = n
    kept, rects = [], []
    for text in src.highlight or []:
        why = rp.check_excerpt(texts, src.page, text)
        found = [] if why else rp.locate_rects(path, src.page, text)
        if why or not found:
            notes.append(f"[{n}] highlight not drawn ({why or 'not locatable on the page image'}): \"{text[:90]}\"")
            continue
        kept.append(text)
        rects += found
    if not src.highlight:
        notes.append(f"[{n}] is a release page with no highlight; pass `highlight` with the exact text")
    title = meta.get("title") or f"{_label(q)} Earnings Release"
    return {"kind": "page", "n": n, "quarter": q, "page": src.page, "label": src.label, "highlight": kept,
            "rects": rects, "_line": f"{title}, p. {src.page}: {len(kept)} passage(s) highlighted"}


def save_set(title: str | None, items: list[dict]) -> str:
    body = {"title": title or "Sources", "items": items}
    sid = hashlib.sha1(json.dumps(body, sort_keys=True).encode()).hexdigest()[:10]
    SETS.mkdir(parents=True, exist_ok=True)
    path = SETS / f"{sid}.json"
    if not path.exists():
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({**body, "id": sid, "created": time.strftime("%Y-%m-%d %H:%M")}, indent=1))
        tmp.replace(path)
    return sid


def load_set(sid: str) -> dict | None:
    if not SET_RE.fullmatch(sid or ""):
        return None
    try:
        return json.loads((SETS / f"{sid}.json").read_text())
    except (OSError, ValueError):
        return None


def cite_url(sid: str, n: int) -> str | None:
    if LINK_MODE == "web":
        return f"{base_url()}/c/{sid}/{n}"
    if LINK_MODE == "none":
        return None
    return f"{VIEW_URI}?set={sid}&n={n}"


def build_set(citations: list[Source], title: str | None = None) -> tuple[str | None, str, list[dict]]:
    """Check the citations, save the set, and return (set id, text for Claude, items for the viewer)."""
    items, problems, notes, seen = [], [], [], {}
    for n, src in enumerate(citations, 1):
        if (src.turn is None) == (src.page is None):
            problems.append(f"[{n}] give either `turn` (call transcript) or `page` (earnings release), not both or neither")
            continue
        make = _turn_item if src.turn is not None else _page_item
        item = make(n, src, seen, problems, notes)
        if item:
            items.append(item)
    if not items:
        return None, "No links made; no citation matched a source.\n- " + "\n- ".join(problems), []
    lines = [i.pop("_line") for i in items]
    sid = save_set(title, items)
    public = [{"n": i["n"], "kind": i["kind"], "quarter": i["quarter"], "turn": i.get("turn"), "page": i.get("page"),
               "label": i.get("label"), "summary": line, "link": cite_url(sid, i["n"])} for i, line in zip(items, lines)]
    if LINK_MODE == "none":
        listing = "\n".join(f"[{p['n']}] {p['summary']}" for p in public)
        out = ("Sources checked. They open in the TRV citation viewer shown with this tool call (tabs [1]..[N]). "
               "Write each footnote as plain [n] after the final punctuation of the sentence it supports:\n" + listing)
    else:
        listing = "\n".join(f"[{p['n']}] {p['link']}\n    {p['summary']}" for p in public)
        out = ("Footnote links. Write each footnote as [[n]](URL) after the final punctuation of the sentence it "
               "supports, reusing the same link for every sentence from that source. The sources also open in the "
               "TRV citation viewer shown with this tool call:\n" + listing)
    if problems:
        out += ("\n\nNo link made for these (re-check with get_transcript / get_earnings_release and call "
                "cite_sources again so the footnote numbers stay 1..N):\n- " + "\n- ".join(problems))
    if notes:
        out += "\n\nTo fix (call cite_sources again with corrected highlight text):\n- " + "\n- ".join(notes)
    return sid, out, public


@mcp.tool(meta={"ui": {"resourceUri": VIEW_URI, "visibility": ["model", "app"]}, "ui/resourceUri": VIEW_URI})
def cite_sources(
    citations: Annotated[list[Source], Field(min_length=1, max_length=15)],
    title: str | None = None,
) -> CallToolResult:
    """Call ONCE per answer, after research and BEFORE writing the answer. Pass every source in footnote
    order (citations[0] is [1]); each is a call turn {quarter, turn} or an earnings-release page
    {quarter, page}, mixed freely. Checks each source, opens the TRV citation viewer in the chat (tabs for
    every source, the analyst question and full turn or the actual PDF page, your `highlight` text marked),
    and returns how to write the footnotes. Then write the answer as your final message."""
    sid, text, public = build_set(citations, title)
    return CallToolResult(
        content=[TextContent(type="text", text=text)],
        structuredContent={"set_id": sid, "title": title or "Sources", "start": f"/c/{sid}/1" if sid else None,
                           "items": public, "message": None if sid else text},
        isError=sid is None,
    )


_IMG = re.compile(r"src='(/img/[^']+\.jpg)'")


@mcp.tool(meta={"ui": {"resourceUri": VIEW_URI, "visibility": ["app"]}})
def citation_view(path: Annotated[str, Field(max_length=200, description="Viewer path, e.g. /c/<set>/1, /t/2026Q3/12, /x/2026Q3/3, /p/2026Q3/2")]) -> CallToolResult:
    """Used by the TRV citation viewer app to load a page (citation tab, transcript turn, Q&A exchange or
    release page). Not for the model."""
    u = urlparse(path if path.startswith("/") else "/" + path)
    p, q = u.path, u.query
    try:
        for _ in range(3):  # follow internal redirects
            status, body, _ = view(p, q)
            if status != 302:
                break
            u = urlparse(body)
            p, q = u.path, u.query
    except ValueError as e:
        status, body = 404, _page("Not found", f"<p class=err>{_e(e)}</p>")
    if not isinstance(body, dict):
        status, body = 404, _page("Not found", "<p class=err>Not a viewer page.</p>")

    def inline(m: re.Match) -> str:
        st, img, _ = view(m[1], "")
        return f"src='data:image/jpeg;base64,{base64.b64encode(img).decode()}'" if st == 200 and isinstance(img, bytes) else m[0]

    page = {"status": status, "path": p + (f"?{q}" if q else ""), "title": body["title"],
            "bar": body["bar"], "body": _IMG.sub(inline, body["body"])}
    return CallToolResult(content=[TextContent(type="text", text=f"{status} {body['title']}")], structuredContent=page)


@mcp.resource(VIEW_URI, name="trv_citation_viewer", mime_type="text/html;profile=mcp-app",
              description="TRV citation viewer (MCP App): tabs for every footnote, highlighted call turns and release pages.",
              meta={"ui": {"prefersBorder": True}})
def viewer_html() -> str:
    return APP_HTML.read_text(encoding="utf-8").replace("/*__CSS__*/", CSS)


# ---------------------------------------------------------------- web pages

CSS = """
:root{color-scheme:light dark;--fg:CanvasText;--bg:Canvas;--muted:color-mix(in srgb,CanvasText 58%,Canvas);
--line:color-mix(in srgb,CanvasText 14%,Canvas);--bg2:color-mix(in srgb,CanvasText 4%,Canvas);--accent:#c8102e;
--analyst:#3a6ea5;--mark:color-mix(in srgb,#ffd400 55%,Canvas)}
*{box-sizing:border-box;min-width:0}html{scroll-padding-top:110px}
body{margin:0;font:15px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif;color:var(--fg);background:var(--bg2)}
.bar{position:sticky;top:0;z-index:2;background:var(--bg);border-bottom:1px solid var(--line);padding:10px 16px 8px}
.bar h1{font-size:15px;margin:0 0 8px;font-weight:600}
.tabs{display:flex;gap:6px;overflow-x:auto;padding-bottom:2px}
.tabs a{flex:none;display:flex;gap:6px;align-items:baseline;text-decoration:none;color:var(--fg);border:1px solid var(--line);
border-radius:999px;padding:3px 11px;font-size:13px;white-space:nowrap;max-width:260px;overflow:hidden;text-overflow:ellipsis}
.tabs a b{color:var(--accent)}.tabs a[aria-current]{background:var(--accent);border-color:var(--accent);color:#fff}
.tabs a[aria-current] b{color:#fff}
main{max-width:860px;margin:0 auto;padding:14px 16px 48px}
.card{background:var(--bg);border:1px solid var(--line);border-radius:12px;overflow:hidden}
.card header{padding:12px 16px 10px;border-bottom:1px solid var(--line)}
h2{font-size:17px;margin:0}.ctx{font-size:13px;color:var(--muted)}
.body{padding:2px 16px 14px}
.turn{margin:12px 0 0;padding:4px 0 4px 12px;border-left:3px solid var(--line)}
.turn.analyst{border-left-color:var(--analyst)}
.turn.cited{border-left-color:var(--accent);background:color-mix(in srgb,var(--accent) 6%,transparent);border-radius:0 8px 8px 0;padding-right:10px}
.who{display:flex;flex-wrap:wrap;gap:4px 8px;align-items:baseline;font-size:13px}
.name{font-weight:600}.aff,.tno{color:var(--muted)}
.pill{font-size:11px;font-weight:600;color:#fff;background:var(--accent);border-radius:999px;padding:0 8px}
.pill.q{background:var(--analyst)}
.turn p{margin:4px 0 0;white-space:pre-wrap}
mark{background:var(--mark);color:inherit;border-radius:3px;padding:0 1px}
.ex{margin:12px 0 0;padding:0;list-style:none}.ex li{margin:4px 0;padding:6px 10px;border-left:3px solid var(--mark);background:var(--bg2);font-size:14px}
.pg{position:relative;margin-top:12px;border:1px solid var(--line)}.pg img{display:block;width:100%;height:auto}
nav.pager{display:flex;justify-content:space-between;gap:12px;margin-top:12px;font-size:13px;flex-wrap:wrap}
a{color:var(--analyst)}.muted{color:var(--muted)}.err{color:var(--accent)}
ul.list{list-style:none;padding:0;margin:0;background:var(--bg);border:1px solid var(--line);border-radius:12px}
ul.list li{padding:10px 16px;border-top:1px solid var(--line)}ul.list li:first-child{border-top:0}
"""

JS = """
addEventListener('load',()=>{
 const mark=document.querySelector('mark'),q=document.querySelector('.turn.question'),
       c=document.querySelector('.turn.cited'),img=document.querySelector('.pg img[data-y]');
 if(img){const go=()=>scrollTo(0,img.getBoundingClientRect().top+scrollY+img.clientHeight*parseFloat(img.dataset.y)-140);
   img.complete?go():img.addEventListener('load',go)}
 else if(mark)mark.scrollIntoView({block:'center'});
 else if(q)q.scrollIntoView({block:'start'});else if(c)c.scrollIntoView({block:'start'});
});
addEventListener('keydown',e=>{if(e.altKey||e.metaKey||e.ctrlKey||/INPUT|SELECT|TEXTAREA/.test(e.target.tagName))return;
 const a=document.querySelector(e.key==='ArrowLeft'?'a[rel=prev]':e.key==='ArrowRight'?'a[rel=next]':'_');if(a)location.href=a.href});
"""


def _e(s) -> str:
    return html.escape(str(s), quote=True)


def _page(title: str, body: str, bar: str = "") -> dict:
    """Page parts. The web server wraps them with _html; the MCP App inserts them into its own shell."""
    return {"title": title, "body": body, "bar": bar}


def _html(parts: dict) -> str:
    title, body, bar = parts["title"], parts["body"], parts["bar"]
    return ("<!doctype html><html lang=en><head><meta charset=utf-8>"
            "<meta name=viewport content='width=device-width,initial-scale=1'>"
            "<meta name=robots content='noindex,nofollow'>"
            f"<title>{_e(title)}</title><style>{CSS}</style></head>"
            f"<body>{bar}<main>{body}</main><script>{JS}</script></body></html>")


def _marked(text: str, excerpts: list[str]) -> str:
    spans = sorted(s for s in (locate(text, x) for x in excerpts) if not isinstance(s, str))
    out, pos = [], 0
    for a, b in spans:
        if a < pos:  # overlapping highlight: skip
            continue
        out += [_e(text[pos:a]), "<mark>", _e(text[a:b]), "</mark>"]
        pos = b
    out.append(_e(text[pos:]))
    return "".join(out)


def _turn_html(t: dict, cls: str, pill: str = "", excerpts: list[str] | None = None) -> str:
    aff = affiliation(t)
    return (f"<section id='t{t['turn']}' class='turn {_e(t['speaker_type'])} {cls}'>"
            f"<div class=who><span class=name>{_e(t['speaker'])}</span>"
            + (f"<span class=aff>{_e(aff)}</span>" if aff else "")
            + f"<span class=tno>Turn {t['turn']}</span>{pill}</div>"
            f"<p>{_marked(t['text'], excerpts or [])}</p></section>")


def _tabs(s: dict, cur: int) -> str:
    out = []
    for i in s["items"]:
        name = i.get("label") or (f"{_label(i['quarter'])} turn {i['turn']}" if i["kind"] == "turn"
                                  else f"{_label(i['quarter'])} release p.{i['page']}")
        cur_attr = " aria-current=page" if i["n"] == cur else ""
        out.append(f"<a href='/c/{s['id']}/{i['n']}'{cur_attr} title='{_e(name)}'><b>[{i['n']}]</b>{_e(name)}</a>")
    return (f"<div class=bar><h1>{_e(s.get('title') or 'Sources')}</h1>"
            f"<nav class=tabs aria-label='Sources'>{''.join(out)}</nav></div>")


def _bq(back: str) -> str:
    return f"?back={quote(back)}" if back else ""


def _turn_view(q: str, turns: list[dict], turn: int, excerpts: list[str], cited: bool, back: str = "") -> str:
    by = {t["turn"]: t for t in turns}
    t = by[turn]
    exs = exchanges(turns)
    ex = next((e for e in exs if turn in e["turns"]), None)
    question = None
    if ex and t["speaker_type"] != "analyst":
        earlier = [m for m in ex["turns"] if m < turn and by[m]["speaker_type"] == "analyst"]
        question = by[earlier[-1]] if earlier else None
    if ex:
        ctx = f"Q&amp;A · Exchange {ex['n']} of {len(exs)} · {_e(ex['analyst'])}" + (f", {_e(ex['firm'])}" if ex["firm"] else "")
    else:
        ctx = "Q&amp;A" if t["section"] == "Q&A" else "Prepared remarks"
    body = _turn_html(question, "question", "<span class='pill q'>Question</span>") if question else ""
    body += _turn_html(t, "cited" if cited else "", "<span class=pill>Cited</span>" if cited else "", excerpts)
    nums = [x["turn"] for x in turns]
    k, qs, bq = nums.index(turn), quote(q), _bq(back)
    prev_a = f"<a href='/t/{qs}/{nums[k - 1]}{bq}'>← Turn {nums[k - 1]}</a>" if k else "<span></span>"
    next_a = f"<a href='/t/{qs}/{nums[k + 1]}{bq}'>Turn {nums[k + 1]} →</a>" if k + 1 < len(nums) else "<span></span>"
    mid = []
    if ex and len(ex["turns"]) > (2 if question else 1):
        mid.append(f"<a href='/x/{qs}/{ex['n']}{bq}#t{turn}'>Whole exchange ({len(ex['turns'])} turns)</a>")
    if t["url"]:
        mid.append(f"<a href='{_e(t['url'])}'>Transcript PDF ↗</a>")
    return (f"<article class=card><header><h2>{_e(_label(q))} earnings call · Turn {turn} of {t['turn_count']}</h2>"
            f"<div class=ctx>{ctx}</div></header><div class=body>{body}</div></article>"
            f"<nav class=pager>{prev_a}<span>{' · '.join(mid)}</span>{next_a}</nav>")


def _page_view(q: str, page: int, excerpts: list[str], rects: list, img_src: str, back: str = "") -> str:
    _, path, meta = rp.release(q)
    count = len(rp.page_texts(path))
    title = meta.get("title") or f"{_label(q)} Earnings Release"
    y = ""
    if rects:
        with pymupdf.open(path) as doc:
            h = doc[page - 1].rect.height
        y = f" data-y='{max(0.0, min(r[1] for r in rects) / h):.4f}'"
    ex = "".join(f"<li>{_e(x)}</li>" for x in excerpts)
    qs, bq = quote(q), _bq(back)
    prev_a = f"<a href='/p/{qs}/{page - 1}{bq}'>← Page {page - 1}</a>" if page > 1 else "<span></span>"
    next_a = f"<a href='/p/{qs}/{page + 1}{bq}'>Page {page + 1} →</a>" if page < count else "<span></span>"
    pdf = f"<a href='{_e(meta['url'])}#page={page}'>Release PDF ↗</a>" if meta.get("url") else "<span></span>"
    return (f"<article class=card><header><h2>{_e(title)} · Page {page} of {count}</h2>"
            f"<div class=ctx>{_label(q)} earnings release</div></header><div class=body>"
            + (f"<ul class=ex>{ex}</ul>" if ex else "")
            + f"<div class=pg><img src='{_e(img_src)}'{y} alt='{_e(title)} page {page}'></div></div></article>"
            f"<nav class=pager>{prev_a}{pdf}{next_a}</nav>")


def _back_link(back: str) -> str:
    m = re.fullmatch(r"([0-9a-f]{10})/(\d{1,2})", back or "")
    return f"<p><a href='/c/{m[1]}/{m[2]}'>← Back to source [{m[2]}]</a></p>" if m else ""


def _rel(html_s: str, prev_href: str | None, next_href: str | None) -> str:
    """Hidden prev/next links for the arrow keys."""
    return (html_s + (f"<a rel=prev href='{prev_href}' hidden></a>" if prev_href else "")
            + (f"<a rel=next href='{next_href}' hidden></a>" if next_href else ""))


def render_cited(sid: str, n: int) -> tuple[int, str]:
    s = load_set(sid)
    if not s:
        return 404, _page("Not found", "<p class=err>This citation set isn't on this server. "
                                       "Ask Claude to cite the sources again.</p>")
    item = next((i for i in s["items"] if i["n"] == n), None)
    if not item:
        return 302, f"/c/{sid}/{s['items'][0]['n']}"
    if item["kind"] == "turn":
        q, turns = transcript(item["quarter"])
        body = _turn_view(q, turns, item["turn"], item.get("highlight") or [], cited=True, back=f"{sid}/{n}")
        title = f"[{n}] {_label(q)} turn {item['turn']}"
    else:
        q = item["quarter"]
        body = _page_view(q, item["page"], item.get("highlight") or [], item.get("rects") or [],
                          f"/img/c/{sid}/{n}.jpg", back=f"{sid}/{n}")
        title = f"[{n}] {_label(q)} release p.{item['page']}"
    ns = [i["n"] for i in s["items"]]
    k = ns.index(n)
    body = _rel(body, f"/c/{sid}/{ns[k - 1]}" if k else None, f"/c/{sid}/{ns[k + 1]}" if k + 1 < len(ns) else None)
    return 200, _page(title, body, _tabs(s, n))


def render_turn(q: str, turn: int, back: str) -> tuple[int, str]:
    q, turns = transcript(q)
    nums = [t["turn"] for t in turns]
    if turn not in nums:
        return 404, _page("Not found", f"<p class=err>{_e(_label(q))} has no turn {turn}.</p>")
    body = _back_link(back) + _turn_view(q, turns, turn, [], cited=False, back=back)
    k, bq = nums.index(turn), _bq(back)
    body = _rel(body, f"/t/{quote(q)}/{nums[k - 1]}{bq}" if k else None,
                f"/t/{quote(q)}/{nums[k + 1]}{bq}" if k + 1 < len(nums) else None)
    return 200, _page(f"{_label(q)} turn {turn}", body)


def render_exchange(q: str, n: int, back: str) -> tuple[int, str]:
    q, turns = transcript(q)
    by = {t["turn"]: t for t in turns}
    exs = exchanges(turns)
    if not 1 <= n <= len(exs):
        return 404, _page("Not found", f"<p class=err>{_e(_label(q))} has no exchange {n}.</p>")
    ex, bq = exs[n - 1], _bq(back)
    body = "".join(_turn_html(by[m], "question" if by[m]["speaker_type"] == "analyst" else "") for m in ex["turns"])
    head = (f"<article class=card><header><h2>{_e(_label(q))} earnings call · Exchange {n} of {len(exs)}</h2>"
            f"<div class=ctx>{_e(ex['analyst'])}" + (f", {_e(ex['firm'])}" if ex["firm"] else "") + "</div></header>"
            f"<div class=body>{body}</div></article>")
    prev_a = f"<a rel=prev href='/x/{quote(q)}/{n - 1}{bq}'>← Exchange {n - 1}</a>" if n > 1 else "<span></span>"
    next_a = f"<a rel=next href='/x/{quote(q)}/{n + 1}{bq}'>Exchange {n + 1} →</a>" if n < len(exs) else "<span></span>"
    return 200, _page(f"{_label(q)} exchange {n}", _back_link(back) + head + f"<nav class=pager>{prev_a}{next_a}</nav>")


def render_release(q: str, page: int, back: str) -> tuple[int, str]:
    q, path, _ = rp.release(q)
    count = len(rp.page_texts(path))
    if not 1 <= page <= count:
        return 404, _page("Not found", f"<p class=err>The {_e(_label(q))} release has pages 1–{count}.</p>")
    bq = _bq(back)
    body = _back_link(back) + _page_view(q, page, [], [], f"/img/p/{quote(q)}/{page}.jpg", back=back)
    body = _rel(body, f"/p/{quote(q)}/{page - 1}{bq}" if page > 1 else None,
                f"/p/{quote(q)}/{page + 1}{bq}" if page < count else None)
    return 200, _page(f"{_label(q)} release p.{page}", body)


@lru_cache(maxsize=64)
def _jpeg(q: str, page: int, rects: tuple) -> bytes:
    _, path, _ = rp.release(q)
    return base64.b64decode(rp.render(path, page, [list(r) for r in rects])["image"])


def render_index() -> tuple[int, str]:
    files = sorted(SETS.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:25] if SETS.exists() else []
    rows = []
    for f in files:
        s = load_set(f.stem)
        if s:
            rows.append(f"<li><a href='/c/{s['id']}/{s['items'][0]['n']}'>{_e(s.get('title') or 'Sources')}</a> "
                        f"<span class=muted>· {len(s['items'])} source(s) · {_e(s.get('created', ''))}</span></li>")
    body = ("<h2 style='margin:4px 0 12px'>TRV citation viewer</h2>"
            + (f"<ul class=list>{''.join(rows)}</ul>" if rows else "<p class=muted>No citations yet.</p>"))
    return 200, _page("TRV citations", body)


def view(path: str, query: str) -> tuple[int, dict | str | bytes, str]:
    """(status, body, content type). HTML bodies are page parts (dict); for 302 the body is the Location."""
    back = (parse_qs(query).get("back") or [""])[0]
    parts = [p for p in path.split("/") if p]
    html_t = "text/html; charset=utf-8"
    if not parts:
        return (*render_index(), html_t)
    if parts[0] == "c" and len(parts) == 2:
        s = load_set(parts[1])
        return 302, f"/c/{parts[1]}/{s['items'][0]['n'] if s else 1}", html_t
    if parts[0] == "c" and len(parts) == 3 and parts[2].isdigit():
        return (*render_cited(parts[1], int(parts[2])), html_t)
    if parts[0] == "t" and len(parts) == 3 and parts[2].isdigit():
        return (*render_turn(parts[1], int(parts[2]), back), html_t)
    if parts[0] == "x" and len(parts) == 3 and parts[2].isdigit():
        return (*render_exchange(parts[1], int(parts[2]), back), html_t)
    if parts[0] == "p" and len(parts) == 3 and parts[2].isdigit():
        return (*render_release(parts[1], int(parts[2]), back), html_t)
    if parts[:2] == ["img", "c"] and len(parts) == 4 and parts[3].endswith(".jpg"):
        s, n = load_set(parts[2]), parts[3][:-4]
        item = next((i for i in (s or {}).get("items", []) if str(i["n"]) == n and i["kind"] == "page"), None)
        if item:
            return 200, _jpeg(item["quarter"], item["page"], tuple(tuple(r) for r in item.get("rects") or [])), "image/jpeg"
    if parts[:2] == ["img", "p"] and len(parts) == 4 and parts[3][:-4].isdigit() and parts[3].endswith(".jpg"):
        q, _, _ = rp.release(parts[2])
        return 200, _jpeg(q, int(parts[3][:-4]), ()), "image/jpeg"
    return 404, _page("Not found", "<p class=err>Not found. <a href='/'>Recent citations</a></p>"), html_t


def route(path: str, query: str) -> tuple[int, str | bytes, str]:
    """view() with HTML parts wrapped into a full page, for the optional web server."""
    status, body, ctype = view(path, query)
    return status, (_html(body) if isinstance(body, dict) else body), ctype


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        u = urlparse(self.path)
        try:
            status, body, ctype = route(u.path, u.query)
        except ValueError as e:  # unknown quarter, page out of range
            status, body, ctype = 404, _html(_page("Not found", f"<p class=err>{_e(e)}</p>")), "text/html; charset=utf-8"
        except Exception as e:  # never take the MCP server down over a page
            log(f"citation page error {self.path}: {e!r}")
            status, body, ctype = 500, _html(_page("Error", "<p class=err>Could not render this source.</p>")), "text/html; charset=utf-8"
        if status == 302:
            self.send_response(302)
            self.send_header("Location", body)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store" if ctype.startswith("text/") else "max-age=3600")
        self.send_header("X-Robots-Tag", "noindex, nofollow")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):  # quiet: stdout is the MCP channel
        pass


def start_web(port: int = PORT) -> ThreadingHTTPServer | None:
    try:
        srv = ThreadingHTTPServer((HOST, port), _Handler)
    except OSError as e:  # another copy already serves this port; sets are on disk, so its pages are identical
        log(f"TRV Citation Viewer: pages not started on {HOST}:{port} ({e}); assuming another copy serves them")
        return None
    threading.Thread(target=srv.serve_forever, daemon=True, name="trv-citation-web").start()
    log(f"TRV Citation Viewer: pages at http://{HOST}:{port}/  (links use {base_url()})")
    return srv


def main():
    log(f"TRV Citation Viewer (MCP App): reading {DATA_DIR / 'kb'}; sets in {SETS}; footnote links: {LINK_MODE}")
    if LINK_MODE == "web":
        start_web()
    mcp.run()


def pages_main():
    """Pages only, no MCP: `uv run trv-citation-pages`, then point a tunnel at it. Ctrl+C to stop."""
    srv = start_web()
    if srv is None:
        raise SystemExit(f"Port {PORT} is busy (Desktop may already run trv-citation-viewer, which serves the same pages).")
    print(f"Serving http://{HOST}:{PORT}/  -  tunnel it with: cloudflared tunnel --url http://localhost:{PORT}", flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        srv.shutdown()


if __name__ == "__main__":
    main()
