"""Local cached-vector throughput, synthetic data; no model/API or real memory edits."""
import hashlib
import json
from pathlib import Path
import random
import statistics
import time

from cortexterm.memory_v2.embeddings import unit_vector
from cortexterm.memory_v2.retrieval import search_text
from cortexterm.memory_v2.service import MemoryService
from cortexterm.memory_v2.store import make_record


class CachedQuery:
    model_key = 'synthetic-scale-384'

    def __init__(self, vector):
        self.vector = vector

    def embed_query(self, query):
        return self.vector

    def embed_documents(self, texts):
        raise AssertionError('Benchmark requires precomputed document vectors')


def main():
    root = Path('artifacts/semantic-scale').resolve()
    root.mkdir(parents=True, exist_ok=True)
    database = root / f'scale-{time.time_ns()}.sqlite'
    rng = random.Random(20261023)
    vectors = [unit_vector([rng.random() for _ in range(384)]) for _ in range(32)]
    service = MemoryService(root, database, embedder=CachedQuery(vectors[0]))
    source_vectors = service._vectors
    vector_time = []

    def timed_vectors(candidates):
        started = time.perf_counter()
        result = source_vectors(candidates)
        vector_time.append(time.perf_counter()-started)
        return result

    service._vectors = timed_vectors
    report = {'dimensions':384, 'query_encoding_included':False, 'document_encoding_included':False,
              'data':'synthetic short experiences; no raw conversation loading',
              'api_calls':0, 'runs':[]}
    previous = 0
    try:
        for count in (1000, 5000, 10000):
            for begin in range(previous, count, 500):
                records = [make_record(project=service.project, workspace=service.workspace,
                    record_id=f'scale-{i:06}',
                    statement=f'Record {i}: Run pytest with the project virtual environment. '
                              'Keep dependency versions aligned with the repository lockfile. '
                              '检查测试进程使用的解释器、依赖路径和工作目录；修复完成后重跑回归测试。',
                    keywords=['pytest', 'environment', '依赖']) for i in range(begin, min(count,begin+500))]
                service.store.apply(records)
                service.store.cache_vectors(service.embedder.model_key, [
                    (r['id'], hashlib.sha256(search_text(r).encode()).hexdigest(), vectors[i%32])
                    for i,r in enumerate(records)])
            previous = count
            timings, loads = [], []
            for query in ('pytest project environment', '检查测试依赖路径', 'repository lockfile'):
                started = time.perf_counter()
                result = service.search(query, limit=5)
                timings.append(time.perf_counter()-started)
                loads.append(vector_time[-1])
                assert result['trace']['candidate_count'] == count
                assert result['trace']['semantic']['status'] == 'ready'
                assert result['trace']['semantic']['new_vectors'] == 0
            row = {'candidates':count, 'seconds':[round(t,4) for t in timings],
                   'median_seconds':round(statistics.median(timings),4),
                   'vector_read_validate_seconds':[round(t,4) for t in loads],
                   'database_mib':round(database.stat().st_size/1024**2,1)}
            report['runs'].append(row)
            print(json.dumps(row), flush=True)
        (root/'result.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    finally:
        # Delete only this benchmark's exact database files; never the containing directory.
        for suffix in ('', '-wal', '-shm'):
            target = Path(str(database)+suffix)
            assert target.parent.resolve() == root and target.name.startswith('scale-')
            target.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
