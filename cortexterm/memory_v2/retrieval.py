"""Lexical retrieval, reciprocal rank fusion, and explicit recording-time filters."""

from __future__ import annotations

import math
import re
from collections import Counter
from datetime import datetime

_WORDS = re.compile(r"[a-zA-Z0-9_./:-]+|[\u3400-\u9fff]+")
_SEPARATOR = re.compile(r"[_./:-]")
_PARTS = re.compile(r"[^_./:-]+")


def tokenize(text: str) -> list[str]:
    """Tokenize for ranking without allocating a position tuple per word."""
    tokens = []
    for word in _WORDS.findall(text.lower()):
        if word[0] >= "\u3400":
            tokens.extend(word[i:i + 2] for i in range(max(1, len(word) - 1)))
        else:
            tokens.append(word)
            if _SEPARATOR.search(word):
                tokens.extend(part for part in _PARTS.findall(word) if len(part) > 1)
    return tokens


def token_spans(text: str) -> list[tuple[str, int, int]]:
    # Preserve exact symbols AND identifier components; CJK bigrams do not require
    # a language package, unlike whitespace-only tokenization.
    tokens = []
    for match in _WORDS.finditer(text.lower()):
        word, start = match.group(), match.start()
        if word[0] >= "\u3400":
            tokens.extend((word[i:i + 2], start + i, start + min(i + 2, len(word)))
                          for i in range(max(1, len(word) - 1)))
        else:
            tokens.append((word, start, match.end()))
            if _SEPARATOR.search(word):
                tokens.extend((part.group(), start + part.start(), start + part.end())
                              for part in _PARTS.finditer(word) if len(part.group()) > 1)
    return tokens


def bm25(query: str, documents: list[str]) -> list[tuple[int, float]]:
    bags = [Counter(tokenize(doc)) for doc in documents]
    if not bags:
        return []
    terms = set(tokenize(query))
    lengths = [b.total() for b in bags]
    avg = sum(lengths) / len(bags) or 1
    frequencies = {t: sum(t in b for b in bags) for t in terms}
    weights = {t: math.log(1 + (len(bags) - df + .5) / (df + .5))
               for t, df in frequencies.items()}
    scores = []
    for i, (bag, length) in enumerate(zip(bags, lengths)):
        score = 0.0
        for term in terms:
            tf = bag[term]
            if tf:
                score += weights[term] * tf * 2.2 / (tf + 1.2 * (.25 + .75 * length / avg))
        if score > 0:
            scores.append((i, score))
    return sorted(scores, key=lambda v: (-v[1], v[0]))


def search_text(record: dict) -> str:
    """Both retrieval channels use the same document for each record."""
    return record["statement"] + " " + " ".join(record["keywords"] + record["entities"])


def reciprocal_rank_fusion(*rankings: list[tuple[int, float]], k: int = 60):
    """One vote per document per channel; inputs index the SAME candidate array."""
    scores = {}
    for ranking in rankings:
        seen = set()
        for rank, (identity, _) in enumerate(ranking, 1):
            if identity in seen:
                continue
            seen.add(identity)
            scores[identity] = scores.get(identity, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda row: (-row[1], row[0]))


def excerpt(text: str, query: str, limit: int = 1200) -> str:
    if len(text) <= limit:
        return text
    terms = set(tokenize(query))
    hit = next((start for term, start, _ in token_spans(text) if term in terms), 0)
    start = min(max(0, hit - limit // 3), len(text) - limit)
    return ("…" if start else "") + text[start:start + limit] + ("…" if start + limit < len(text) else "")


def parse_time_range(start_time: str | None, end_time: str | None) -> tuple[float, float] | None:
    """Validate an explicit half-open recording-time range; never infer query semantics."""
    if start_time is None and end_time is None:
        return None
    bounds = []
    for name, value in (("start_time", start_time), ("end_time", end_time)):
        if not isinstance(value, str) or not value.strip():
            raise ValueError("start_time and end_time must both be provided as ISO 8601 timestamps with timezone")
        try:
            instant = datetime.fromisoformat(value.strip())
        except ValueError as error:
            raise ValueError(f"{name} must be a valid ISO 8601 timestamp with timezone") from error
        if instant.utcoffset() is None:
            raise ValueError(f"{name} must include a timezone offset, such as +08:00 or Z")
        bounds.append(instant.timestamp())
    if bounds[0] >= bounds[1]:
        raise ValueError("start_time must be earlier than end_time")
    return bounds[0], bounds[1]
