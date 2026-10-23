"""Small local integration smoke; not an Agent-quality benchmark. No paid API calls."""
import json
import os
from pathlib import Path
import time

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"

from cortexterm.config import CORTEXTERM_DIR
from cortexterm.memory_v2.embeddings import LocalEmbedder
from cortexterm.memory_v2.service import MemoryService
from cortexterm.memory_v2.store import make_record


def main():
    root = Path("artifacts/semantic-smoke")
    root.mkdir(parents=True, exist_ok=True)
    db = root / (str(time.time_ns()) + ".sqlite")
    encoder = LocalEmbedder(CORTEXTERM_DIR / "models")
    service = MemoryService(root, db, embedder=encoder)
    documents = {
        "approval": "Clear threading.Event before publishing the permission prompt. Otherwise an immediate approval may lose its wakeup and leave the worker blocked.",
        "environment": "Run the test suite with the interpreter inside the repository virtual environment so the installed dependencies match.",
        "export": "Export invoice records as CSV files for the accounting department.",
    }
    service.store.apply([make_record(project=service.project, workspace=service.workspace,
                        statement=text, record_id=identity) for identity, text in documents.items()])
    results = []
    for question in ["点了允许却一直卡着怎么办", "怎样保证运行检查时用的是项目安装依赖的那个环境", "昨晚吃了什么饭"]:
        result = service.search(question, limit=3)
        results.append({"query": question, "ids": [r["id"] for r in result["results"]], "trace": result["trace"]})
    repeated = service.search("点了允许却一直卡着怎么办", limit=3)
    assert repeated["trace"].get("semantic", {}).get("status") == "ready", repeated["trace"]
    assert repeated["trace"]["semantic"]["new_vectors"] == 0
    result = {"model": encoder.model_key, "documents": documents, "results": results,
              "second_query_new_vectors": 0, "paid_api_calls": 0,
              "scope": "handwritten integration examples only; not proof of accuracy improvement"}
    # Retain all similarities, including rejected candidates, to explain misses.
    with service.store.connect() as connection:
        vectors = {row["id"]: json.loads(row["vector"]) for row in connection.execute(
            "SELECT id,vector FROM vectors WHERE model=?", (encoder.model_key,))}
    result["cosine_scores"] = [{"query": row["query"], "scores": {
        identity: round(sum(a * b for a, b in zip(encoder.embed_query(row["query"]), vector)), 6)
        for identity, vector in vectors.items()}} for row in results]
    (root / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
