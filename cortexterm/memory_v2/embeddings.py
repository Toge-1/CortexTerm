"""Local multilingual E5 encoder. Network access is confined to explicit setup."""
from __future__ import annotations

from functools import lru_cache
import math
from pathlib import Path
import re
import threading
from typing import NamedTuple

MODEL_ID = "intfloat/multilingual-e5-small"
WINDOW_TOKENS = 448
WINDOW_OVERLAP = 64


def _window_ranges(count):
    for start in range(0, max(1, count), WINDOW_TOKENS - WINDOW_OVERLAP):
        end = min(start + WINDOW_TOKENS, count)
        yield start, end
        if end == count:
            break


class HistoryWindow(NamedTuple):
    """Original character offsets for evidence and the decoded token slice for E5."""
    start: int
    end: int
    passage: str


def _history_windows(tokenizer, text):
    encoded = tokenizer(text, add_special_tokens=False, return_offsets_mapping=True,
                        truncation=False, verbose=False)
    tokens, offsets = encoded["input_ids"], encoded["offset_mapping"]
    return tuple(HistoryWindow(
        offsets[start][0] if start else 0,
        offsets[end - 1][1] if end < len(tokens) else len(text),
        tokenizer.decode(tokens[start:end], skip_special_tokens=True),
    ) for start, end in _window_ranges(len(tokens)))


def unit_vector(values):
    if not isinstance(values, (list, tuple)):
        raise ValueError("Embedding must be a numeric array")
    vector = [float(v) for v in values]
    if not vector or any(not math.isfinite(v) for v in vector):
        raise ValueError("Embedding contains empty or non-finite values")
    norm = math.sqrt(sum(v * v for v in vector))
    if not math.isfinite(norm) or norm == 0:
        raise ValueError("Embedding has zero or invalid norm")
    return [v / norm for v in vector]


class LocalEmbedder:
    """384-dimensional CPU embeddings, cached weights; no automatic downloads."""

    def __init__(self, cache_dir: Path):
        self.cache_dir = Path(cache_dir)
        self._model = None
        self._loaded_key = None
        self._lock = threading.RLock()
        self._cached_windows = lru_cache(maxsize=1024)(_history_windows)

    @property
    def model_key(self):
        ref = self.cache_dir / "models--intfloat--multilingual-e5-small" / "refs" / "main"
        try:
            revision = ref.read_text(encoding="utf-8").strip()
        except OSError as error:
            raise RuntimeError("Local embedding model missing; run python -m cortexterm.memory_v2 setup-semantic") from error
        if not re.fullmatch(r"[0-9a-f]{40}", revision):
            raise ValueError("Invalid cached embedding model revision")
        return f"{MODEL_ID}@{revision}:e5-prefix:history{WINDOW_TOKENS}-overlap{WINDOW_OVERLAP}:v2"

    def _load(self):
        key = self.model_key
        if self._model is None or key != self._loaded_key:
            try:
                from sentence_transformers import SentenceTransformer
            except ImportError as error:
                raise RuntimeError("Install cortexterm[semantic] to enable local embeddings") from error
            revision = key.split("@", 1)[1].split(":", 1)[0]
            self._model = SentenceTransformer(MODEL_ID, revision=revision, device="cpu",
                cache_folder=str(self.cache_dir), local_files_only=True, trust_remote_code=False)
            self._loaded_key = key
        return self._model

    def history_splitter(self):
        """Resolve the tokenizer once per search, after scope and time filtering."""
        with self._lock:
            tokenizer = self._load().tokenizer

        def split(text):
            # Avoid retaining arbitrarily large tool outputs between queries.
            windows = self._cached_windows if len(text) <= 8192 else _history_windows
            with self._lock:
                return windows(tokenizer, text)

        return split

    def _encode(self, texts, prefix):
        with self._lock:
            model = self._load()
            pieces, owners = [], []
            for i, text in enumerate(texts):
                if isinstance(text, HistoryWindow):
                    # A subword at a window edge can tokenize differently in isolation.
                    # Send this slice straight to E5 as one independently ranked passage.
                    pieces.append(prefix + text.passage)
                    owners.append(i)
                    continue
                tokens = model.tokenizer.encode(text, add_special_tokens=False)
                # Queries and structured memories still require one vector per record.
                for start, end in _window_ranges(len(tokens)):
                    pieces.append(prefix + model.tokenizer.decode(tokens[start:end], skip_special_tokens=True))
                    owners.append(i)
            encoded = model.encode(pieces, batch_size=32, normalize_embeddings=True,
                                   show_progress_bar=False).tolist()
            sums = [[0.0] * len(encoded[0]) for _ in texts]
            for owner, vector in zip(owners, encoded):
                sums[owner] = [a + b for a, b in zip(sums[owner], vector)]
            return [unit_vector(row) for row in sums]

    def embed_documents(self, texts):
        return self._encode(texts, "passage: ") if texts else []

    @lru_cache(maxsize=128)
    def _query(self, query, model_key):
        return tuple(self._encode([query], "query: ")[0])

    def embed_query(self, query):
        return list(self._query(query, self.model_key))


def download_model(cache_dir: Path):
    """Called only by the explicit setup command, never by ordinary search."""
    from sentence_transformers import SentenceTransformer
    model = SentenceTransformer(MODEL_ID, device="cpu", cache_folder=str(cache_dir), trust_remote_code=False)
    # Some hub releases don't create refs/main when fetching via a resolved SHA.
    revision = getattr(model[0].auto_model.config, "_commit_hash", None)
    if revision and re.fullmatch(r"[0-9a-f]{40}", revision):
        ref = Path(cache_dir) / "models--intfloat--multilingual-e5-small" / "refs" / "main"
        ref.parent.mkdir(parents=True, exist_ok=True)
        ref.write_text(revision, encoding="utf-8")
    return LocalEmbedder(cache_dir).model_key
