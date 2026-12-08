"""Two independent search indexes built straight from the per-file knowledge base (data/kb):

  press  <- data/kb/press_releases + data/kb/earnings_press_releases
  calls  <- data/kb/transcripts    + data/kb/presentations

Each index is built only from the files and their .metadata.json (the same inputs a Bedrock
Knowledge Base would get), so each MCP server stands on its own. Text files are one row each;
PDFs are one row per page. Search = vector + keyword (BM25), merged by reciprocal-rank fusion.

  uv run trv-build-index            # both groups (rebuilds data/index from data/kb)
"""
from __future__ import annotations

import json
import re
from functools import lru_cache

import lancedb
import pyarrow as pa
import pymupdf

from . import config
from .config import log
from . import embed
from .embed import get_embedder

KB_DIR = config.DATA_DIR / "kb"
INDEX_DIR = config.DATA_DIR / "index"
GROUPS = {"press": ["press_releases", "earnings_press_releases"], "calls": ["transcripts", "presentations"]}

_STR = ["id", "file", "folder", "doc_type", "quarter_label", "date", "title", "speaker", "speaker_type", "role",
        "firm", "section", "slide_title", "presenter", "presenter_role", "url", "text", "header", "meta"]
_INT = ["year", "quarter", "turn", "turn_count", "page", "page_count", "part"]


def _schema(dim: int) -> pa.Schema:
    return pa.schema([(c, pa.string()) for c in _STR] + [(c, pa.int32()) for c in _INT] +
                     [("tags", pa.list_(pa.string())), ("vector", pa.list_(pa.float32(), dim))])


def _read_items(group: str) -> list[dict]:
    rows = []
    for folder in GROUPS[group]:
        d = KB_DIR / folder
        if not d.exists():
            continue
        for meta_path in sorted(d.glob("*.metadata.json")):
            f = meta_path.with_name(meta_path.name[: -len(".metadata.json")])
            if not f.exists():
                continue
            meta = json.loads(meta_path.read_text()).get("metadataAttributes", {})
            base = {"file": f.name, "folder": folder, "meta": json.dumps(meta, ensure_ascii=False)}
            for k in _STR + _INT:
                if k in meta and k not in base:
                    base[k] = meta[k]
            if meta.get("doc_type") == "call_transcript_turn":
                base["title"] = (f"{meta.get('quarter_label')} earnings call, {meta.get('speaker')} "
                                 f"(turn {meta.get('turn')} of {meta.get('turn_count')})")
            elif meta.get("doc_type") == "call_presentation_page":
                base["title"] = f"{meta.get('quarter_label')} presentation p.{meta.get('page')}: {meta.get('slide_title', '')}"
            else:
                base["title"] = meta.get("title") or f.stem
            base["tags"] = list(meta.get("tags") or [])
            if f.suffix == ".txt":
                raw = f.read_text()
                header, _, body = raw.partition("\n\n---\n\n") if "\n\n---\n\n" in raw else ("", "", raw)
                rows.append({**base, "id": f.name, "part": 0, "header": header.strip(), "text": body.strip()})
            elif f.suffix == ".pdf":
                with pymupdf.open(f) as pdf:
                    for i, page in enumerate(pdf):
                        text = re.sub(r"[ \t]+", " ", page.get_text("text")).strip()
                        if len(text.split()) < 3:
                            continue
                        rows.append({**base, "id": f"{f.name}#p{i + 1}", "part": i, "header": "", "text": text,
                                     "page": meta.get("page") or (i + 1)})
    for r in rows:
        for c in _STR:
            r[c] = "" if r.get(c) is None else str(r[c])
        for c in _INT:
            try:
                r[c] = int(r.get(c) or 0)
            except (TypeError, ValueError):
                r[c] = 0
    return rows


def _embed_text(r: dict) -> str:
    who = f"{r['speaker']} ({r['role'] or r['firm']}): " if r["speaker"] else ""
    pres = f" Presented by {r['presenter']}." if r["presenter"] else ""
    return f"{r['title']} {r['quarter_label']}{pres}\n{who}{r['text']}"


def build(group: str) -> int:
    rows = _read_items(group)
    if not rows:
        log(f"  index '{group}': no files in {KB_DIR} yet")
        return 0
    emb = get_embedder()
    vecs = emb.passages_cached([_embed_text(r) for r in rows])
    for r, v in zip(rows, vecs):
        r["vector"] = v.tolist()
    path = INDEX_DIR / group
    path.mkdir(parents=True, exist_ok=True)
    db = lancedb.connect(str(path))
    tbl = db.create_table("items", data=pa.Table.from_pylist(rows, schema=_schema(emb.dim)), mode="overwrite")
    tbl.create_fts_index("text", use_tantivy=False, replace=True)
    (path / "stamp.json").write_text(json.dumps({"embedder": emb.name, "rows": len(rows)}))
    log(f"  index '{group}': {len(rows)} items ({emb.last_new} newly embedded)")
    return len(rows)


def build_all() -> None:
    for g in GROUPS:
        build(g)


class Store:
    """Read side, used by an MCP server. Reopens the index when trv-build-index rebuilds it."""

    def __init__(self, group: str):
        self.group = group
        self.path = INDEX_DIR / group
        self._mtime = None
        self._tbl = None

    def table(self):
        stamp = self.path / "stamp.json"
        if not stamp.exists():
            raise RuntimeError("The knowledge base isn't built yet. Run:  uv run trv-build-index")
        m = stamp.stat().st_mtime
        if m != self._mtime:
            info = json.loads(stamp.read_text())
            if info.get("embedder") != embed.expected_name():
                raise RuntimeError("The index was built with a different search model. Run:  uv run trv-build-index")
            self._tbl = lancedb.connect(str(self.path)).open_table("items")
            self._mtime = m
        return self._tbl

    def rows(self, where: str | None = None, limit: int = 100000) -> list[dict]:
        q = self.table().search()
        if where:
            q = q.where(where)
        cols = _STR + _INT + ["tags"]
        return q.select(cols).limit(limit).to_list()

    def search(self, query: str, where: str | None = None, tags: list[str] | None = None,
               limit: int = 8, person: str | None = None) -> list[dict]:
        tbl = self.table()
        k = max(limit * 6, 40)
        cols = _STR + _INT + ["tags"]
        vq = tbl.search(get_embedder().query(query), vector_column_name="vector").metric("cosine")
        if where:
            vq = vq.where(where, prefilter=True)
        hits = [vq.select(cols).limit(k).to_list()]
        try:
            fq = tbl.search(query, query_type="fts")
            if where:
                fq = fq.where(where, prefilter=True)
            hits.append(fq.select(cols).limit(k).to_list())
        except Exception:
            pass
        score, rows = {}, {}
        for h in hits:
            for rank, r in enumerate(h):
                score[r["id"]] = score.get(r["id"], 0) + 1 / (60 + rank)
                rows.setdefault(r["id"], r)
        want = {t.lower() for t in tags or []}
        p = (person or "").lower()
        out = []
        for rid in sorted(score, key=score.get, reverse=True):
            r = rows[rid]
            if want and not want & {t.lower() for t in r.get("tags") or []}:
                continue
            if p and not any(p in (r.get(c) or "").lower() for c in ("speaker", "firm", "presenter")):
                continue
            out.append({**r, "score": round(score[rid], 4)})
            if len(out) >= limit:
                break
        return out


def q(v) -> str:
    return "'" + str(v).replace("'", "''") + "'"


def where(**f) -> str | None:
    parts = []
    for k, v in f.items():
        if v in (None, "", []):
            continue
        if k == "date_from":
            parts.append(f"date >= {q(v)}")
        elif k == "date_to":
            parts.append(f"date <= {q(v)}")
        elif isinstance(v, (list, tuple, set)):
            parts.append(f"{k} IN ({', '.join(q(x) for x in v)})")
        elif isinstance(v, int):
            parts.append(f"{k} = {v}")
        else:
            parts.append(f"{k} = {q(v)}")
    return " AND ".join(parts) or None


@lru_cache(maxsize=2)
def store(group: str) -> Store:
    return Store(group)


def main() -> None:
    build_all()


if __name__ == "__main__":
    main()
