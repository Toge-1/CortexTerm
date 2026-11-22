"""JSON-lines CUDA encoder worker; compatible with the existing Python 3.9 env.

Loads the product encoder directly without importing the Python 3.11+ app.
Only dependencies/device differ; token windows, prefixes, pooling and model
revision are the product implementation. No downloads or chat API calls.
"""
from __future__ import annotations

import argparse
import contextlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import traceback

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"
os.environ["TOKENIZERS_PARALLELISM"] = "false"


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--cache-dir", required=True, type=Path)
    p.add_argument("--batch-size", type=int, default=8)
    args = p.parse_args()
    import torch
    if not torch.cuda.is_available():
        raise RuntimeError("CUDA is not available in the embedding worker")
    torch.set_num_threads(2)
    torch.backends.cuda.matmul.allow_tf32 = False
    torch.backends.cudnn.allow_tf32 = False
    path = Path(__file__).resolve().parents[1] / "cortexterm/memory_v2/embeddings.py"
    spec = importlib.util.spec_from_file_location("product_e5_encoder", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    class GPUEncoder(module.LocalEmbedder):
        def _load(self):
            model = super()._load()
            if not getattr(model, "_recall_cuda_configured", False):
                model.to("cuda")
                original = model.encode

                def encode(*positional, **kwargs):
                    kwargs["batch_size"] = args.batch_size
                    return original(*positional, **kwargs)

                model.encode = encode
                model._recall_cuda_configured = True
            return model

    encoder = GPUEncoder(args.cache_dir)
    import importlib.metadata as metadata
    print(json.dumps({"ready": True, "model": encoder.model_key, "device": torch.cuda.get_device_name(0),
                      "torch": torch.__version__, "cuda": torch.version.cuda, "batch_size": args.batch_size,
                      "sentence_transformers": metadata.version("sentence-transformers"),
                      "transformers": metadata.version("transformers"), "python": sys.version}), flush=True)
    for line in sys.stdin:
        try:
            request = json.loads(line)
            with contextlib.redirect_stdout(sys.stderr):
                if request["op"] == "documents":
                    result = encoder.embed_documents(request["texts"])
                elif request["op"] == "query":
                    result = encoder.embed_query(request["text"])
                elif request["op"] == "close":
                    return
                else:
                    raise ValueError("Unknown encoder operation")
            print(json.dumps({"result": result}), flush=True)
        except Exception as error:
            traceback.print_exc(file=sys.stderr)
            print(json.dumps({"error": f"{type(error).__name__}: {error}"}), flush=True)


if __name__ == "__main__":
    main()
