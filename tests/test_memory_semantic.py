"""Scoped fusion and cache behavior; deterministic encoders, no model downloads/API calls."""
import json
import sqlite3

import pytest

from cortexterm.memory_v2.embeddings import unit_vector
from cortexterm.memory_v2.retrieval import reciprocal_rank_fusion
from cortexterm.memory_v2.retrieval import tokenize, token_spans
from cortexterm.memory_v2.service import MemoryService, TurnRecorder
from cortexterm.memory_v2.store import make_record, MemoryStore


class Encoder:
    model_key = "fixture-v1"

    def __init__(self):
        self.texts = []
        self.queries = []

    def embed_documents(self, texts):
        self.texts.extend(texts)
        return [[1, 0] if "approval" in t or "Event" in t else [0, 1] for t in texts]

    def embed_query(self, query):
        self.queries.append(query)
        return [1, 0]


@pytest.fixture
def memory(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    return MemoryService(root, tmp_path / "memory.sqlite", embedder=Encoder())


def fact(memory, text, identity, **kwargs):
    record = make_record(project=memory.project, workspace=memory.workspace,
                         statement=text, record_id=identity, **kwargs)
    memory.store.apply([record])
    return record


def test_semantic_recalls_without_lexical_overlap_and_fuses_same_ids(memory):
    fact(memory, "approval Event ordering", "semantic")
    fact(memory, "点了允许以后还是卡住", "lexical")
    result = memory.search("点了允许以后还是卡住")
    assert {r["id"] for r in result["results"]} == {"semantic", "lexical"}
    assert result["trace"]["channels"] == {"bm25": ["lexical"], "semantic": ["semantic"]}
    assert result["trace"]["strategy"] == "bm25+semantic+rrf"
    ranks = reciprocal_rank_fusion([(0, 999), (1, 1)], [(1, .99), (2, .9)])
    assert ranks[0][0] == 1
    assert ranks[0][1] == pytest.approx(1 / 62 + 1 / 61)
    assert len(ranks) == 3


def test_cache_reuses_and_invalidates_text_and_model(memory):
    fact(memory, "approval", "m")
    memory.search("query")
    memory.search("query")
    assert len(memory.embedder.texts) == 1
    with memory.store.connect() as db:
        db.execute("UPDATE memories SET statement='approval changed' WHERE id='m'")
    memory.search("query")
    assert len(memory.embedder.texts) == 2
    memory.embedder.model_key = "fixture-v2"
    memory.search("query")
    assert len(memory.embedder.texts) == 3


def test_hot_vectors_skip_database_and_reload_json_or_binary(memory, monkeypatch):
    from unittest.mock import Mock

    fact(memory, "approval in terminal", "binary")
    fact(memory, "approval in editor", "legacy")
    memory.search("approval")
    with memory.store.connect() as db:
        assert db.execute("SELECT DISTINCT typeof(vector) FROM vectors").fetchall()[0][0] == "blob"
        db.execute("UPDATE vectors SET vector='[1, 0]' WHERE id='legacy'")
    restarted = MemoryService(memory.root, memory.store.path, embedder=Encoder())
    fetch = Mock(wraps=restarted.store.cached_vectors)
    monkeypatch.setattr(restarted.store, "cached_vectors", fetch)
    assert len(restarted.search("approval")["results"]) == 2
    assert set(fetch.call_args.args[1]) == {"binary", "legacy"}
    fetch.reset_mock()
    assert len(restarted.search("Event")["results"]) == 2
    fetch.assert_not_called()
    assert not restarted.embedder.texts
    with memory.store.connect() as db:  # A different connection supersedes a hot record.
        db.execute("UPDATE memories SET status='superseded' WHERE id='legacy'")
    assert [r["id"] for r in restarted.search("Event")["results"]] == ["binary"]


def test_bm25_and_overlap_detection_use_the_same_tokens():
    text = "中 中文标点。pkg.module::call_a ../src/File.py / - İ 42 Café 甲abc乙"
    assert tokenize(text) == [word for word, _, _ in token_spans(text)]


def test_evicted_vectors_reload_without_inference(memory, monkeypatch):
    from cortexterm.memory_v2 import service

    monkeypatch.setattr(service, "_HOT_VECTOR_LIMIT", 1)
    fact(memory, "approval A", "a")
    fact(memory, "approval B", "b")
    first = memory.search("approval")["results"]
    second = memory.search("approval")["results"]
    assert [r["id"] for r in first] == [r["id"] for r in second]
    assert len(memory._hot_vectors) == 1
    assert len(memory.embedder.texts) == 2


def test_filter_before_either_channel_and_before_encoding(memory):
    fact(memory, "approval in range", "visible", recorded_at=1780000000)
    fact(memory, "approval outside time", "old", recorded_at=1)
    fact(memory, "approval superseded", "stale", recorded_at=1780000000)
    with memory.store.connect() as db:
        db.execute("UPDATE memories SET status='superseded' WHERE id='stale'")
    foreign = make_record(project="other-repo", workspace="other-workspace", statement="approval secret",
                          record_id="foreign", recorded_at=1780000000)
    memory.store.apply([foreign])
    result = memory.search("approval", start_time="2026-01-01T00:00:00Z", end_time="2027-01-01T00:00:00Z")
    assert [r["id"] for r in result["results"]] == ["visible"]
    assert len(memory.embedder.texts) == 1
    assert "in range" in memory.embedder.texts[0]


def test_time_only_never_encodes_and_limit_applies_after_fusion(memory):
    turn = TurnRecorder("approval", turn_id="turn")
    turn.recorded_at = 1780000000
    memory.capture(turn)
    browse = memory.search("", start_time="2026-01-01T00:00:00Z", end_time="2027-01-01T00:00:00Z")
    assert browse["trace"]["strategy"] == "chronological"
    assert memory.embedder.texts == memory.embedder.queries == []
    fact(memory, "approval", "m")
    assert len(memory.search("approval", limit=1)["results"]) == 1


def test_threshold_can_return_no_semantic_matches(memory):
    fact(memory, "unrelated material", "other")
    assert memory.search("不同措辞")["results"] == []


def test_encoder_failure_falls_back_without_partial_bad_cache(memory):
    fact(memory, "approval", "m")
    memory.embedder.embed_documents = lambda texts: [[float("nan"), 1]]
    result = memory.search("approval")
    assert result["results"][0]["id"] == "m"
    assert result["trace"]["strategy"] == "bm25"
    assert result["trace"]["semantic"]["status"] == "unavailable"
    with memory.store.connect() as db:
        assert db.execute("SELECT count(*) FROM vectors").fetchone()[0] == 0


def test_old_vector_schema_migrates_without_touching_authoritative_data(tmp_path):
    path = tmp_path / "old.sqlite"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE vectors(id TEXT,model TEXT,vector TEXT,PRIMARY KEY(id,model))")
        db.execute("INSERT INTO vectors VALUES('id','old','[1,0]')")
    store = MemoryStore(path)
    assert store.cached_vectors("old", {"id": "new-text-hash"}) == {}
    with store.connect() as db:
        assert db.execute("SELECT vector FROM vectors").fetchone()[0] == "[1,0]"


def test_bad_dimensions_fail_explicitly_then_lexical_still_works(memory):
    fact(memory, "approval", "m")
    memory.embedder.embed_query = lambda query: [1, 0, 0]
    result = memory.search("approval")
    assert result["trace"]["semantic"]["status"] == "unavailable"
    assert result["results"][0]["id"] == "m"
    with pytest.raises(ValueError):
        unit_vector([0, 0])
