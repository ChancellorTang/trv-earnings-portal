"""Smoke test for trv-citation-viewer against the real data/kb. Run:
    uv run python -m trv_ir.servers.smoke_citations
Writes a few small citation sets to data/citation_sets (harmless)."""
from __future__ import annotations

import os
import re
import sys
import urllib.error
import urllib.request

from . import citation_viewer as cv
from . import release_pages as rp

PORT = 8799
ok = True


def check(name: str, cond: bool, detail: str = "") -> None:
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name + (f"  ({detail[:300]})" if detail and not cond else ""))


def get(path: str) -> tuple[int, bytes, str]:
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    try:
        r = urllib.request.build_opener(NoRedirect).open(f"http://127.0.0.1:{PORT}{path}", timeout=30)
        return r.status, r.read(), r.headers.get("Content-Type", "")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Location", "")


def main() -> None:
    q = cv.available()[0]
    _, turns = cv.transcript(q)
    prep = next(t for t in turns if t["section"] != "Q&A" and len(t["text"]) > 200)
    sentence = re.split(r"(?<=[.!?])\s+", prep["text"])[1]
    first_q = next(t["turn"] for t in turns if t["section"] == "Q&A" and t["speaker_type"] == "analyst")
    mgmt = next(t for t in turns if t["turn"] > first_q and t["speaker_type"] == "management")
    _, path, _ = rp.release(q)
    texts = rp.page_texts(path)
    line = next(ln.strip() for ln in texts[0].splitlines()
                if len(ln.split()) >= 5 and rp.check_excerpt(texts, 1, ln.strip()) is None)

    sources = [
        cv.Source(quarter=q, turn=prep["turn"], label="Prepared remark", highlight=[sentence]),
        cv.Source(quarter=q, turn=mgmt["turn"], label="Q&A answer"),
        cv.Source(quarter=q, page=1, label="Release headline", highlight=[line]),
    ]

    # ---- MCP App mode (default): cite_sources returns structured content for the viewer
    cv.LINK_MODE = "ui"
    res = cv.cite_sources(sources, title="Smoke test")
    sc, out = res.structuredContent, res.content[0].text
    check("cite_sources returns a set + 3 items", bool(sc["set_id"]) and len(sc["items"]) == 3, out)
    check("no problems reported", "No link made" not in out and "To fix" not in out, out)
    check("ui:// footnote links", out.count(f"{cv.VIEW_URI}?set=") == 3, out)
    sid = sc["set_id"]
    meta = cv.mcp._tool_manager.get_tool("cite_sources").meta
    check("cite_sources declares the viewer", meta["ui"]["resourceUri"] == cv.VIEW_URI)
    check("citation_view is app-only", cv.mcp._tool_manager.get_tool("citation_view").meta["ui"]["visibility"] == ["app"])
    html_app = cv.viewer_html()
    check("viewer resource is self-contained HTML", "ui/initialize" in html_app and "/*__CSS__*/" not in html_app
          and "<script src" not in html_app)
    v = cv.citation_view(f"/c/{sid}/1").structuredContent
    check("app: cited turn renders with tabs + highlight", v["status"] == 200 and v["bar"].count("<b>[") == 3 and "<mark>" in v["body"])
    v = cv.citation_view(f"/c/{sid}/3").structuredContent
    check("app: release page image inlined", "src='data:image/jpeg;base64," in v["body"] and "/img/" not in v["body"])
    v = cv.citation_view(f"/c/{sid}").structuredContent
    check("app: set path follows redirect to [1]", v["path"] == f"/c/{sid}/1")
    check("app: browse turn", cv.citation_view(f"/t/{q}/{mgmt['turn']}?back={sid}/2").structuredContent["status"] == 200)
    check("app: whole exchange", "Exchange 1 of" in cv.citation_view(f"/x/{q}/1").structuredContent["body"])
    check("app: unknown quarter -> 404", cv.citation_view("/t/1999Q1/1").structuredContent["status"] == 404)
    check("app: image path rejected", cv.citation_view(f"/img/p/{q}/1.jpg").structuredContent["status"] == 404)

    cv.LINK_MODE = "none"
    out_none = cv.build_set(sources[:1])[1]
    check("none mode: plain [n] footnotes", "plain [n]" in out_none and "ui://" not in out_none, out_none)

    # ---- web mode (the old hosted pages)
    cv.LINK_MODE = "web"
    saved_base = os.environ.pop("TRV_CITATION_BASE_URL", None)  # a tunnel address in .env would change the links
    out = cv.build_set(sources, title="Smoke test")[1]
    urls = re.findall(r"http://127\.0\.0\.1:\d+/c/([0-9a-f]{10})/(\d+)", out)
    check("web mode returns 3 local links", len(urls) == 3, out)
    os.environ["TRV_CITATION_BASE_URL"] = "https://example.trycloudflare.com/"
    out2 = cv.build_set([cv.Source(quarter=q, turn=mgmt["turn"])])[1]
    check("links use TRV_CITATION_BASE_URL", "https://example.trycloudflare.com/c/" in out2, out2)
    del os.environ["TRV_CITATION_BASE_URL"]
    if saved_base is not None:
        os.environ["TRV_CITATION_BASE_URL"] = saved_base

    cite = lambda srcs: cv.build_set(srcs)[1]
    bad = cite([cv.Source(quarter=q, turn=9999), cv.Source(quarter=q, turn=prep["turn"]),
                           cv.Source(quarter=q, turn=prep["turn"])])
    check("bad turn reported", "has no turn 9999" in bad)
    check("duplicate reported", "same turn as" in bad)
    check("missing highlight on prepared remarks flagged", "no highlight" in bad)
    check("wrong-page highlight flagged",
          "highlight not drawn" in cite([cv.Source(quarter=q, page=2, highlight=[line])]))

    srv = cv.start_web(PORT)
    check("web server started", srv is not None)
    st, body, _ = get(f"/c/{sid}/1")
    html = body.decode()
    check("/c/<set>/1 renders", st == 200)
    check("tabs for all 3 sources", html.count("<b>[") == 3)
    check("prepared-remarks sentence highlighted", "<mark>" in html)
    st, body, _ = get(f"/c/{sid}/2")
    check("Q&A turn shows the analyst question", st == 200 and "Question</span>" in body.decode())
    st, body, _ = get(f"/c/{sid}/3")
    check("release page view renders", st == 200 and "/img/c/" in body.decode() and "data-y=" in body.decode())
    st, body, ctype = get(f"/img/c/{sid}/3.jpg")
    check("highlighted page image is a JPEG", st == 200 and body[:2] == b"\xff\xd8" and ctype == "image/jpeg")
    st, _, loc = get(f"/c/{sid}")
    check("/c/<set> redirects to [1]", st == 302 and loc.endswith("/1"))
    st, body, _ = get(f"/t/{q}/{mgmt['turn']}?back={sid}/2")
    check("browse turn + back link", st == 200 and "Back to source [2]" in body.decode())
    st, body, _ = get(f"/x/{q}/1")
    check("whole exchange", st == 200 and "Exchange 1 of" in body.decode())
    st, body, _ = get(f"/p/{q}/2")
    check("browse release page", st == 200 and "Page 2 of" in body.decode())
    st, body, _ = get(f"/img/p/{q}/2.jpg")
    check("plain page image", st == 200 and body[:2] == b"\xff\xd8")
    check("index lists sets", b"Smoke test" in get("/")[1])
    check("unknown set -> 404", get("/c/0000000000/1")[0] == 404)
    check("unknown quarter -> 404", get("/t/1999Q1/1")[0] == 404)
    check("bad path -> 404", get("/nope")[0] == 404)
    srv.shutdown()
    print("ALL PASS" if ok else "SOME CHECKS FAILED")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
