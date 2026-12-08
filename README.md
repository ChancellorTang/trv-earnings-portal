# TRV Earnings Portal

Ask Claude questions about Travelers (TRV) earnings and get short answers with footnote links. Each link opens the cited call turn or earnings-release page, with the quoted text highlighted, in Claude's browser pane.

It has three local MCP servers that Claude Desktop starts for you, plus one Claude Skill:

| Part | What it does |
|---|---|
| `trv-earnings-calls` | Searches call transcripts (by speaker turn) and slides with their presenters. Tools: `list_calls`, `search_calls`, `compare_quarters`, `get_transcript`, `get_slides`, `get_slide_presenters`, `list_speakers`, `list_tags` |
| `trv-press-releases` | Searches newsroom and quarterly earnings releases. Tools: `search_press_releases`, `list_press_releases`, `get_press_release`, `get_earnings_release`, `list_tags` |
| `trv-citation-viewer` | `cite_sources` checks each citation and returns one link per footnote. It also serves the evidence pages at `http://127.0.0.1:8765` |
| `trv-earnings-analyst` Skill | Tells Claude how to research, check and cite: data servers → `cite_sources` → a short answer with `[[n]](link)` footnotes |

**Coverage:** Q1 2025 to Q3 2026 (7 calls, 449 speaker turns, 160 slides, 7 earnings releases and 68 newsroom releases). The knowledge base is in `data/kb` and its search index in `data/index`. This repo doesn't include the ingestion pipeline, so the data stays fixed at that range.

## Requirements
- macOS with **Claude Desktop**. The servers run locally over stdio.
- **uv**, which installs Python 3.11–3.13 for you: `brew install uv`
- **cloudflared**, for clickable citation links: `brew install cloudflared`
- Internet access the first time a search runs, to download the search model (about 130 MB from Hugging Face). It's cached after that.

## Setup

```bash
# 1. Get the code and install
git clone <repo-url> trv-earnings-portal
cd trv-earnings-portal
uv sync

# 2. Settings
cp .env.example .env

# 3. Check that it works (the first run downloads the search model)
uv run trv-test-servers      # calls every data tool, should end with "All tools answered."
uv run trv-test-citations    # citation links and pages, should end with "ALL PASS"
```

**4. Register the servers with Claude Desktop.** Open `~/Library/Application Support/Claude/claude_desktop_config.json` and copy the three entries from `claude_desktop_config.example.json` into its `"mcpServers"` section, keeping any entries already there. Then:
- Replace `/FULL/PATH/TO/uv` with the output of `which uv`. Desktop doesn't use your shell's PATH, so plain `uv` fails with "No executable file".
- Replace `/FULL/PATH/TO/trv-earnings-portal` with the output of `pwd` from inside the repo.
- Keep the server names exactly as they are, because the Skill calls tools by those names.

**5. Make the citation links open inside Claude.** Claude opens `https://` links in its browser pane, but it sends `http://127.0.0.1` links to your default browser. To get an `https://` address, run a tunnel in its own Terminal window and leave it open:

```bash
cloudflared tunnel --url http://localhost:8765
```

Copy the `https://….trycloudflare.com` address it prints into `.env`:

```
TRV_CITATION_BASE_URL=https://<random-words>.trycloudflare.com
```

**6. Restart Claude Desktop.** Quit it with Cmd+Q and reopen it. The three servers should appear under Settings → Connectors (or the tools menu in a chat).

**7. Install the Skill.** In Claude, open the Skills settings and upload `skills/trv-earnings-analyst.skill`. The same content is in `skills/trv-earnings-analyst/SKILL.md` if you'd rather read it or upload the folder.

**8. Try it** in a new chat:
> On the Q3 2026 call, what did management say about prior-year reserve development in Business Insurance, and what did the analyst ask that prompted it?

You should get a short answer of 2–5 sentences with `[1]`, `[2]`… footnotes. Clicking one opens the source in Claude's pane: for example, page 1 of the release with the $234 million PYD bullet highlighted, or Dan Frey's answer to David Motemaden (Evercore ISI).

## Running it day to day
- Claude Desktop starts and stops the servers itself. You don't need to run them.
- Keep the **tunnel** running whenever you want clickable links. A Quick Tunnel gets **a new address every time it starts**, so after each restart you have to update `TRV_CITATION_BASE_URL` and restart Desktop, and links in older answers stop working. For an address that stays the same, use Tailscale Funnel (`tailscale funnel 8765`, free) or host the pages yourself.
- The evidence pages are public to anyone who has the address, though the addresses are random and the pages are marked `noindex`. The data is Travelers' public IR material.
- The Mac has to stay awake for the links to load.

## Layout
```
trv_ir/config.py              paths and settings (.env)
trv_ir/kbstore.py, embed.py   LanceDB search (vector + keyword) over data/index; trv-build-index rebuilds it
trv_ir/taxonomy.py            the 20 topic tags used by list_tags / tag filters
trv_ir/servers/               earnings_calls, press_releases, citation_viewer (+ citation_entry launcher,
                              release_pages), smoke / smoke_citations (tests)
data/kb/                      the knowledge base: transcripts/ (one .txt per speaker turn), presentations/
                              (one PDF per slide), press_releases/, earnings_press_releases/ (PDFs); each
                              file has a .metadata.json beside it
data/index/                   prebuilt search index (calls, press)
data/citation_sets/           written at runtime, one JSON file per cited answer (gitignored)
skills/                       the trv-earnings-analyst Skill (folder + packaged .skill)
```

## Troubleshooting
| Symptom | Fix |
|---|---|
| Desktop shows "No executable file" or the server fails to start | The `command` path is wrong. Use the full path from `which uv` |
| "The index was built with a different search model" | Leave `FASTEMBED_MODEL` at its default, or run `uv run trv-build-index` to re-embed `data/kb` (this takes a few minutes) |
| "The knowledge base isn't built yet" | `data/index` is missing. Run `uv run trv-build-index` |
| Footnote links open Safari or Chrome instead of Claude | `TRV_CITATION_BASE_URL` isn't set, or it isn't `https://`. Set it, then restart Desktop |
| Footnote links show a Cloudflare error | The tunnel stopped or its address changed. Restart it, update `.env`, restart Desktop |
| "Port 8765 is busy" | Another copy is already serving the pages (usually Desktop's `trv-citation-viewer`). That's fine |
| Citation server crashes | Check `data/logs/citation-viewer.log` |

## Known limitations
- 122 analyst follow-up turns are tagged `speaker_type: management`, though their `speaker_role` is still "Analyst". The Skill works around this, but a filter on `speaker_type="management"` can still return analyst questions.
- Slides are matched to presenters heuristically, and a few low-confidence matches may be wrong.
- There are no financial supplements or internal data. The Skill says so when a question needs them.
