"""Exercise the product windowing and cache paths without downloading a model."""
import json
import re
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from cortexterm.memory_v2.embeddings import LocalEmbedder
from cortexterm.memory_v2.service import MemoryService, TurnRecorder


class WordTokenizer:
    def __init__(self):
        self.history = []

    def __call__(self, text, **kwargs):
        assert not kwargs["add_special_tokens"] and not kwargs["truncation"]
        self.history.append(text)
        words = list(re.finditer(r"\S+", text))
        return {"input_ids": [m.group() for m in words], "offset_mapping": [m.span() for m in words]}

    def encode(self, text, **kwargs):
        # No history window should pass through the query/experience splitter again.
        assert "noise" not in text
        return text.split()

    def decode(self, tokens, **kwargs):
        return " ".join(tokens)


class Model:
    def __init__(self):
        self.tokenizer = WordTokenizer()
        self.inputs = []

    def encode(self, pieces, **kwargs):
        self.inputs.extend(pieces)
        rows = [[1, 0] if "needle" in piece else [0, 1] for piece in pieces]
        return SimpleNamespace(tolist=lambda: rows)


def open_memory(tmp_path, monkeypatch):
    encoder = LocalEmbedder(tmp_path)
    model = Model()
    monkeypatch.setattr(encoder, "_load", lambda: model)
    return MemoryService(tmp_path, tmp_path / "memory.sqlite", embedder=encoder)


@pytest.fixture
def memory(tmp_path, monkeypatch):
    monkeypatch.setattr(LocalEmbedder, "model_key", "test-windows")
    return open_memory(tmp_path, monkeypatch)


@pytest.mark.parametrize("count,sizes", [
    (1, [1]), (448, [448]), (449, [448, 65]), (832, [448, 448]), (833, [448, 448, 65]),
])
def test_windows_have_exact_overlap_and_no_redundant_tail(memory, count, sizes):
    words = [str(i) for i in range(count)]
    text = "  " + " \t".join(words) + "\n"
    windows = memory.embedder.history_splitter()(text)
    assert len(windows) == len(sizes)
    assert windows[0].start == 0 and windows[-1].end == len(text)
    for i, (window, size) in enumerate(zip(windows, sizes)):
        expected = words[384 * i:384 * i + size]
        assert window.passage.split() == expected
        assert text[window.start:window.end].split() == expected


def test_raw_windows_are_ranked_separately_and_readable_offline(memory):
    body = "noise  " * 830 + "末尾\tneedle 🌟\n"
    memory.capture(TurnRecorder(body, turn_id="t"))
    assert memory.index_vectors()["new_vectors"] == 3
    pieces = memory.embedder._load().inputs
    assert len(pieces) == 3
    assert [len(piece.split()) - 1 for piece in pieces] == [448, 448, 67]
    assert pieces[0].startswith("passage: user : ") and pieces[-1].startswith("passage: noise ")

    restarted = MemoryService(memory.root, memory.store.path, embedder=memory.embedder)
    result = restarted.search("needle")
    hit, = result["results"]
    assert result["trace"]["channels"] == {"bm25": [hit["id"]], "semantic": [hit["id"]]}
    assert result["trace"]["semantic"]["new_vectors"] == 0
    assert "_window" not in hit
    assert hit["statement"] == body[hit["chunk_start"]:] == "noise  " * 64 + "末尾\tneedle 🌟\n"
    offline = MemoryService(memory.root, memory.store.path)
    assert offline.read(hit["id"])["evidence"][0]["quote"] == hit["statement"]
    assert restarted.read("t#chunk:0:1600")["evidence"][0]["quote"] == body[1600:3400]
    assert offline.read("t#chunk:0:20:10") is None
    assert offline.read("t#chunk:0:0:99999") is None
    assert offline.read("t#chunk:1:0:10") is None


def test_overlap_collapses_one_match_but_retains_distinct_positions(memory):
    body = "noise " * 400 + "needle " + "noise " * 500 + "needle"
    memory.capture(TurnRecorder(body, turn_id="t"))
    result = memory.search("needle")
    assert len(result["trace"]["channels"]["bm25"]) == 3
    assert sorted(len(r["matched_chunk_ids"]) for r in result["results"]) == [1, 2]


def test_long_tool_input_under_token_limit_stays_in_one_window(memory):
    turn = TurnRecorder("request", turn_id="t")
    turn.append({"role": "assistant_tool_call", "toolName": "write_file",
                 "input": {"content": "long_identifier " * 200 + "needle"}})
    memory.capture(turn)
    result = memory.search("needle")
    assert result["trace"]["candidate_count"] == 2
    hit, = result["results"]
    assert hit["statement"].startswith("assistant_tool_call write_file: ")
    assert hit["chunk_start"] == 0 and hit["chunk_end"] > 1800
    assert memory.read(hit["id"])["statement"] == hit["statement"]


def test_encoding_failure_keeps_token_windows_for_bm25(memory, monkeypatch):
    memory.capture(TurnRecorder("noise " * 600 + "needle", turn_id="t"))

    def fail(texts):
        raise RuntimeError("encoding failed")

    monkeypatch.setattr(memory.embedder, "embed_documents", fail)
    result = memory.search("needle")
    assert result["trace"]["semantic"] == {"status": "unavailable", "reason": "encoding failed"}
    hit, = result["results"]
    assert hit["statement"] == "noise " * 218 + "needle"
    assert memory.read(hit["id"])["statement"] == hit["statement"]


def test_unavailable_tokenizer_keeps_lexical_recall_without_caching_pooled_vectors(memory):
    memory.capture(TurnRecorder("noise " * 600 + "needle", turn_id="t"))
    memory.embedder._load().tokenizer = None
    result = memory.search("needle")
    assert result["trace"]["strategy"] == "bm25"
    assert result["trace"]["semantic"]["status"] == "unavailable"
    assert "needle" in result["results"][0]["statement"]
    assert not memory.embedder._load().inputs


def test_restart_reuses_layout_for_large_logs_without_initializing_splitter(memory, monkeypatch):
    body = "noise \t " * 1300 + "needle  末尾\n"
    memory.capture(TurnRecorder(body, turn_id="log"))
    first = memory.search("needle")
    assert memory.embedder._load().tokenizer.history == ["user : " + body]
    assert first["trace"]["semantic"]["new_vectors"] == 4
    with memory.store.connect() as db:
        layout = db.execute("SELECT windows FROM history_layouts").fetchone()[0]
        assert len(json.loads(layout)) == 4 and "noise" not in layout

    restarted = open_memory(memory.root, monkeypatch)
    factory = Mock(side_effect=AssertionError("cached windows must bypass the tokenizer"))
    monkeypatch.setattr(restarted.embedder, "history_splitter", factory)
    assert restarted.index_vectors()["new_vectors"] == 0
    again = restarted.search("needle")
    assert again["results"] == first["results"]
    assert again["trace"]["channels"] == first["trace"]["channels"]
    assert again["trace"]["semantic"]["new_vectors"] == 0
    assert restarted.embedder._load().inputs == ["query: needle"]
    factory.assert_not_called()


def test_only_new_or_changed_messages_need_splitting(memory, monkeypatch):
    memory.capture(TurnRecorder("unchanged", turn_id="one"))
    memory.index_vectors()
    memory.capture(TurnRecorder("needle", turn_id="two"))
    tracker = memory.embedder._load().tokenizer.history
    tracker.clear()
    assert memory.search("needle")["trace"]["semantic"]["new_vectors"] == 1
    assert tracker == ["user : needle"]

    # A same-length edit leaves the window ID unchanged but changes its digest.
    with memory.store.connect() as db:
        db.execute("UPDATE turns SET events=replace(events,'needle','thread') WHERE id='two'")
    tracker.clear()
    assert memory.index_vectors()["new_vectors"] == 1
    assert tracker == ["user : thread"]
    assert not memory.search("needle")["results"]

    tracker.clear()
    monkeypatch.setattr(LocalEmbedder, "model_key", "changed-tokenizer")
    assert memory.index_vectors()["new_vectors"] == 2
    assert sorted(tracker) == ["user : thread", "user : unchanged"]


def test_incomplete_vector_cache_repairs_only_the_affected_event(memory, monkeypatch):
    body = "noise " * 900 + "needle"
    memory.capture(TurnRecorder(body, turn_id="log"))
    memory.capture(TurnRecorder("unaffected", turn_id="other"))
    first = memory.search("needle")
    with memory.store.connect() as db:
        db.execute("DELETE FROM vectors WHERE id LIKE 'log#chunk:%' AND id NOT LIKE 'log#chunk:0:0:%'")
    restarted = open_memory(memory.root, monkeypatch)
    again = restarted.search("needle")
    assert again["results"] == first["results"]
    assert again["trace"]["semantic"]["new_vectors"] == 2
    assert restarted.embedder._load().tokenizer.history == ["user : " + body]
    assert restarted.index_vectors()["new_vectors"] == 0


def test_existing_vector_database_and_damaged_layout_reuse_embeddings(memory, monkeypatch):
    memory.capture(TurnRecorder("needle", turn_id="log"))
    memory.index_vectors()
    with memory.store.connect() as db:
        db.execute("DROP TABLE history_layouts")  # Simulate the pre-layout database.
    upgraded = open_memory(memory.root, monkeypatch)
    assert upgraded.index_vectors()["new_vectors"] == 0
    assert upgraded.embedder._load().tokenizer.history == ["user : needle"]
    with upgraded.store.connect() as db:
        db.execute("UPDATE history_layouts SET windows='[]'")
    recovered = open_memory(memory.root, monkeypatch)
    result = recovered.search("needle")
    assert result["trace"]["semantic"]["new_vectors"] == 0
    assert result["trace"]["candidate_count"] == 1
    assert recovered.index_vectors()["new_vectors"] == 0
    assert recovered.embedder._load().tokenizer.history == ["user : needle"]


def test_layout_is_built_only_for_visible_messages_in_requested_range(memory):
    for identity, stamp in [("visible", 1780000000), ("old", 1), ("future", 1790000000),
                            ("foreign", 1780000000)]:
        turn = TurnRecorder(identity, turn_id=identity)
        turn.recorded_at = stamp
        memory.capture(turn)
    with memory.store.connect() as db:
        db.execute("UPDATE turns SET workspace='another-checkout' WHERE id='foreign'")
    memory.search("visible", now=datetime(2026, 7, 1, tzinfo=timezone.utc),
                  start_time="2026-01-01T00:00:00Z", end_time="2027-01-01T00:00:00Z")
    assert memory.embedder._load().tokenizer.history == ["user : visible"]
    with memory.store.connect() as db:
        assert [row[0] for row in db.execute("SELECT event_id FROM history_layouts")] == ["visible:0"]
