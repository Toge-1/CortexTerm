"""Exercise the product windowing and cache paths without downloading a model."""
import re
from types import SimpleNamespace

import pytest

from cortexterm.memory_v2.embeddings import LocalEmbedder
from cortexterm.memory_v2.service import MemoryService, TurnRecorder


class WordTokenizer:
    def __call__(self, text, **kwargs):
        assert not kwargs["add_special_tokens"] and not kwargs["truncation"]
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


@pytest.fixture
def memory(tmp_path, monkeypatch):
    encoder = LocalEmbedder(tmp_path)
    model = Model()
    monkeypatch.setattr(encoder, "_load", lambda: model)
    monkeypatch.setattr(LocalEmbedder, "model_key", "test-windows")
    return MemoryService(tmp_path, tmp_path / "memory.sqlite", embedder=encoder)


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
