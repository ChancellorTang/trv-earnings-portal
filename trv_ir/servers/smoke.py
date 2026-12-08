"""Test both MCP servers locally, the way Claude Desktop runs them (stdio), and call every tool.

  uv run trv-test-servers
  uv run trv-test-servers --query "catastrophe losses"
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from ..config import PROJECT_ROOT


def _data(res):
    """A tool's result as Python data. Lists arrive as one content item per element."""
    sc = getattr(res, "structuredContent", None)
    if isinstance(sc, dict) and "result" in sc:
        return sc["result"]
    items = [c.text for c in res.content if getattr(c, "text", None) is not None]
    try:
        parsed = [json.loads(t) for t in items]
    except Exception:
        return "\n".join(items)
    return parsed[0] if len(parsed) == 1 else parsed


def _short(data) -> str:
    if isinstance(data, str):
        return data[:160].replace("\n", " ")
    if isinstance(data, list):
        first = data[0] if data else {}
        keys = ", ".join(f"{k}={str(v)[:40]!r}" for k, v in list(first.items())[:4]) if isinstance(first, dict) else ""
        return f"{len(data)} item(s); first: {keys}"
    if isinstance(data, dict):
        return "; ".join(f"{k}={str(v)[:50]!r}" for k, v in list(data.items())[:4])
    return str(data)[:160]


async def _run(module: str, calls: list[tuple[str, dict]]) -> int:
    params = StdioServerParameters(command=sys.executable, args=["-m", module], cwd=str(PROJECT_ROOT))
    failures = 0
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            info = await s.initialize()
            tools = [t.name for t in (await s.list_tools()).tools]
            print(f"\n== {info.serverInfo.name}  ({len(tools)} tools: {', '.join(tools)})")
            ctx: dict = {}
            for name, args in calls:
                args = {k: (v.format(**ctx) if isinstance(v, str) else [x.format(**ctx) if isinstance(x, str) else x for x in v] if isinstance(v, list) else v) for k, v in args.items()}
                res = await s.call_tool(name, args)
                data = _data(res)
                bad = bool(res.isError) or (isinstance(data, dict) and "error" in data)
                failures += bad
                print(f"  {'✗' if bad else '✓'} {name}({', '.join(f'{k}={v!r}' for k, v in args.items())})"
                      f"\n      {_short(data)}")
                if name == "list_calls" and not bad:
                    first = data[0] if isinstance(data, list) else data
                    ctx["q"] = first["quarter"]
    return failures


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Start both MCP servers over stdio and call every tool")
    ap.add_argument("--query", default="artificial intelligence")
    a = ap.parse_args(argv)
    calls = [("list_calls", {}),
             ("search_calls", {"query": a.query, "limit": 3}),
             ("search_calls", {"query": a.query, "section": "qa", "speaker_type": "analyst", "limit": 2}),
             ("search_calls", {"query": "capital and share repurchases", "document": "presentation",
                               "person": "Frey", "limit": 2}),
             ("compare_quarters", {"topic": "personal auto", "quarters": ["{q}"]}),
             ("get_transcript", {"quarter": "{q}", "section": "prepared_remarks", "max_chars": 2000}),
             ("get_slides", {"quarter": "{q}", "page": 4}),
             ("get_slide_presenters", {"quarter": "{q}"}),
             ("list_speakers", {"quarter": "{q}"}),
             ("list_tags", {})]
    press = [("search_press_releases", {"query": a.query, "limit": 3}),
             ("list_press_releases", {"limit": 5}),
             ("get_press_release", {"id_or_title": "Travelers"}),
             ("get_earnings_release", {"quarter": "Q1 2025", "max_chars": 1500}),
             ("list_tags", {})]
    fails = asyncio.run(_run("trv_ir.servers.earnings_calls", calls))
    fails += asyncio.run(_run("trv_ir.servers.press_releases", press))
    print(f"\n{'All tools answered.' if not fails else f'{fails} call(s) failed.'}")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
