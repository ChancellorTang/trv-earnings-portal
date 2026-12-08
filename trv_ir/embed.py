"""Embeddings for search: fastembed (local ONNX model, no server)."""
from __future__ import annotations

import hashlib
import sqlite3
from functools import lru_cache

import numpy as np

from . import config


class Embedder:
    def __init__(self, model: str):
        from fastembed import TextEmbedding
        self.name = f"fastembed:{model}"
        self.m = TextEmbedding(model_name=model, cache_dir=str(config.CACHE_DIR / "models"))
        self.dim = len(next(iter(self.m.query_embed(["x"]))))

    def passages(self, texts: list[str]) -> np.ndarray:
        return np.array(list(self.m.passage_embed(texts, batch_size=8)), dtype=np.float32)

    def passages_cached(self, texts: list[str]) -> np.ndarray:
        """Like passages(), but reuses vectors computed on earlier runs (data/cache/embeddings.sqlite)."""
        config.CACHE_DIR.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(config.CACHE_DIR / "embeddings.sqlite")
        db.execute("CREATE TABLE IF NOT EXISTS v (k TEXT PRIMARY KEY, vec BLOB)")
        keys = [hashlib.sha1(f"{self.name}\x1f{t}".encode()).hexdigest() for t in texts]
        have = {}
        for i in range(0, len(keys), 500):
            part = keys[i:i + 500]
            rows = db.execute(f"SELECT k, vec FROM v WHERE k IN ({','.join('?' * len(part))})", part)
            have.update({k: np.frombuffer(b, dtype=np.float32) for k, b in rows})
        todo = [i for i, k in enumerate(keys) if k not in have]
        if todo:
            new = self.passages([texts[i] for i in todo])
            db.executemany("INSERT OR REPLACE INTO v VALUES (?, ?)",
                           [(keys[i], v.astype(np.float32).tobytes()) for i, v in zip(todo, new)])
            db.commit()
            for i, v in zip(todo, new):
                have[keys[i]] = v
        db.close()
        self.last_new = len(todo)
        return np.stack([have[k] for k in keys]) if keys else np.zeros((0, self.dim), np.float32)

    def query(self, text: str) -> np.ndarray:
        return np.array(next(iter(self.m.query_embed([text]))), dtype=np.float32)


def expected_name() -> str:
    """Name of the configured search model, without loading it."""
    return f"fastembed:{config.FASTEMBED_MODEL}"


@lru_cache(maxsize=1)
def get_embedder() -> Embedder:
    return Embedder(config.FASTEMBED_MODEL)
