# TRV Earnings Portal: MCP App edition

Ask Claude questions about Travelers (TRV) earnings and get short answers with numbered footnotes. The sources open in an **MCP App viewer inside the chat**. It has a tab for every footnote and shows the analyst question with the full call turn, or the actual earnings-release PDF page, with the quoted text highlighted. **Nothing is hosted and you don't need a tunnel.** Everything runs locally over MCP.

This edition replaces the hosted citation pages (a local web server plus a Cloudflare tunnel) with an MCP App. The old behavior is still there if you set `TRV_FOOTNOTE_LINKS=web`.

It has three local MCP servers that Claude Desktop starts for you, plus one Claude Skill:

| Part | What it does |
|---|---|
| `trv-earnings-calls` | Searches call transcripts (by speaker turn) and slides with their presenters. Tools: `list_calls`, `search_calls`, `compare_quarters`, `get_transcript`, `get_slides`, `get_slide_presenters`, `list_speakers`, `list_tags` |
| `trv-press-releases` | Searches newsroom and quarterly earnings releases. Tools: `search_press_releases`, `list_press_releases`, `get_press_release`, `get_earnings_release`, `list_tags` |
| `trv-citation-viewer` | **MCP App.** `cite_sources` checks each citation and opens the viewer (`ui://trv-citations/viewer.html`). The viewer loads its pages through the app-only tool `citation_view` |
| `trv-earnings-analyst` Skill | Tells Claude how to research, check and cite: data servers → `cite_sources` → a short answer with footnotes |

**Coverage:** Q1 2025 to Q3 2026 (7 calls, 449 speaker turns, 160 slides, 7 earnings releases and 68 newsroom releases). The knowledge base is in `data/kb` and its search index is in `data/index`.

## How the MCP App works

```
Claude ──tools/call cite_sources──▶ trv-citation-viewer (stdio)
       ◀── text (how to write footnotes) + structuredContent {set_id, items, start}
       │   the tool's _meta.ui.resourceUri = ui://trv-citations/viewer.html
       ├──resources/read ui://…/viewer.html──▶ one self-contained HTML file (citation_app.html)
       └─ shows it in a sandboxed iframe and passes it the tool result over postMessage
viewer ──tools/call citation_view {path:"/c/<set>/2"}──▶ server returns {bar, body} HTML parts
                                                         (PDF pages inlined as data: JPEGs)
```

- `cite_sources` is visible to both the model and the app. It saves the citation set to `data/citation_sets/<id>.json` and returns the set's id.
- `citation_view` has visibility `["app"]`, so the model never sees it. It renders any viewer page: `/c/<set>/<n>` (a footnote tab), `/t/<quarter>/<turn>`, `/x/<quarter>/<exchange>` or `/p/<quarter>/<page>`. It uses the same renderer as the old web pages.
- The viewer handles the MCP Apps protocol messages itself (`ui/initialize`, `ui/notifications/tool-result`, `tools/call`, `ui/open-link`, `ui/request-display-mode`, `ui/notifications/size-changed`). It needs no SDK and no CDN, so the host's default CSP is enough.
- Tabs, previous/next turn, the whole exchange, previous/next page and Back all work inside the app. "Transcript PDF ↗" and "Release PDF ↗" ask Claude to open the PDF.

### Footnote links in the answer text (`TRV_FOOTNOTE_LINKS`)

| Value | Footnotes in Claude's answer | Notes |
|---|---|---|
| `ui` (default) | `[[1]](ui://trv-citations/viewer.html?set=…&n=1)` | **The experiment.** Does Claude make `ui://` links clickable? Most likely they show as plain text or do nothing. The viewer above the answer works either way |
| `none` | plain `[1]` | The cleanest setup with no hosting: read the answer, then click the matching tab in the viewer |
| `web` | `https://…/c/<set>/1` | The original hosted pages (port 8765 plus a tunnel). See "Web mode" below |

## Requirements
- macOS with **Claude Desktop**, in a version that supports MCP Apps. The servers run locally over stdio.
- **uv**, which installs Python 3.11–3.13 for you: `brew install uv`
- Internet access the first time a search runs, to download the search model (about 130 MB from Hugging Face). It's cached after that.

## Setup

```bash
# 1. Unzip and install
cd trv-earnings-portal
uv sync

# 2. Settings
cp .env.example .env          # TRV_FOOTNOTE_LINKS=ui by default; set none or web if you prefer

# 3. Check that it works (the first run downloads the search model)
uv run trv-test-servers       # calls every data tool, should end with "All tools answered."
uv run trv-test-citations     # citation sets, the MCP App tool/resource and web mode, should end with "ALL PASS"
```

**4. Register the servers with Claude Desktop.** The config file is `~/Library/Application Support/Claude/claude_desktop_config.json`. Desktop doesn't use your shell's PATH, so each entry needs the full path to `uv` (from `which uv`) and to this folder. Keep the server names exactly as they are, because the Skill calls tools by those names.

To do this automatically, run the following from inside the folder. It backs up the config, then adds the three entries with your paths filled in and keeps everything else in the file:

```bash
CFG="$HOME/Library/Application Support/Claude/claude_desktop_config.json"
cp "$CFG" "$CFG.bak-$(date +%Y%m%d%H%M%S)" 2>/dev/null
uv run python - "$CFG" "$(which uv)" "$(pwd)" <<'EOF'
import json, os, sys
cfg, uv, repo = sys.argv[1:]
d = json.load(open(cfg)) if os.path.exists(cfg) else {}
servers = json.load(open("claude_desktop_config.example.json"))["mcpServers"]
for s in servers.values():
    s["command"] = uv
    s["args"] = [repo if a == "/FULL/PATH/TO/trv-earnings-portal" else a for a in s["args"]]
d.setdefault("mcpServers", {}).update(servers)
json.dump(d, open(cfg, "w"), indent=2)
print("Added:", ", ".join(servers))
EOF
```

To do it by hand instead, copy the three entries from `claude_desktop_config.example.json` into the file's `"mcpServers"` section, replacing `/FULL/PATH/TO/uv` and `/FULL/PATH/TO/trv-earnings-portal`.

If you already registered the original version from another folder, point the entries at this folder instead.

**5. Restart Claude Desktop.** Quit with Cmd+Q and reopen it. The servers read `.env` only when they start.

**6. Install the Skill.** In Claude, open the Skills settings and upload `skills/trv-earnings-analyst.skill`, replacing the older version.

**7. Try it** in a **new** chat:
> On the Q3 2026 call, what did management say about prior-year reserve development in Business Insurance, and what did the analyst ask that prompted it?

The `cite_sources` call should show the viewer in the chat with tabs [1], [2]…, followed by a short answer with footnotes. Click the tabs to switch sources, and use the pager links to move through the transcript or the release. Then click a `ui://` footnote in the answer to see whether your Claude build does anything with it.

## Web mode (the original hosted pages)
Set `TRV_FOOTNOTE_LINKS=web` in `.env`. The citation server then also serves the pages at `http://127.0.0.1:8765`, and footnotes become web links. For those links to open in Claude's pane, install cloudflared (`brew install cloudflared`) and run `cloudflared tunnel --url http://localhost:8765` in a terminal outside Claude. Put the `https://…trycloudflare.com` address it prints into `TRV_CITATION_BASE_URL`, then restart Desktop. To serve the pages without MCP, run `uv run trv-citation-pages`.

## Layout
```
trv_ir/config.py              paths and settings (.env)
trv_ir/kbstore.py, embed.py   LanceDB search (vector + keyword) over data/index; trv-build-index rebuilds it
trv_ir/taxonomy.py            the 20 topic tags used by list_tags / tag filters
trv_ir/servers/               earnings_calls, press_releases (data servers, unchanged)
                              citation_viewer.py: MCP App (cite_sources, citation_view, ui:// resource)
                              citation_app.html: the viewer the resource serves
                              citation_entry (launcher + crash log), release_pages, smoke / smoke_citations
data/kb/                      the knowledge base: transcripts/, presentations/, press_releases/,
                              earnings_press_releases/; each file has a .metadata.json beside it
data/index/                   prebuilt search index (calls, press)
data/citation_sets/           written at runtime, one JSON file per cited answer
skills/                       the trv-earnings-analyst Skill (folder + packaged .skill)
```

## Troubleshooting
| Symptom | Fix |
|---|---|
| Desktop shows "No executable file" or the server fails to start | The `command` path is wrong. Use the full path from `which uv` |
| `cite_sources` runs but no viewer appears | Your Claude client doesn't show MCP Apps yet. Update Desktop, or use `TRV_FOOTNOTE_LINKS=web` |
| The viewer says "Could not load" | The host blocked the app's `citation_view` call. Check that `trv-citation-viewer` is connected and its tools are allowed |
| `ui://` footnotes aren't clickable | Expected on current clients. Use the viewer tabs, or set `TRV_FOOTNOTE_LINKS=none` for plain `[n]` footnotes |
| "The index was built with a different search model" | Leave `FASTEMBED_MODEL` at its default, or run `uv run trv-build-index` to re-embed `data/kb` |
| "The knowledge base isn't built yet" | `data/index` is missing. Run `uv run trv-build-index` |
| Citation server crashes | Check `data/logs/citation-viewer.log` |

## Known limitations
- 122 analyst follow-up turns are tagged `speaker_type: management`, though their `speaker_role` is still "Analyst". The Skill works around this, but a filter on `speaker_type="management"` can still return analyst questions.
- Slides are matched to presenters heuristically, and a few low-confidence matches may be wrong.
- There are no financial supplements or internal data. The Skill says so when a question needs them.
- MCP App support varies by Claude client and version. The viewer was tested against the MCP Apps spec (2026-01-26) with a stand-in host, not inside Claude Desktop itself.
