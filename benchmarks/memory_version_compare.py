"""Offline comparison of two real Git revisions; no network or model API calls.

python -m benchmarks.memory_version_compare --output artifacts/memory-compare-20261022

Ranking replay reuses historical model extractions. Contract probes are hand-written
failure scenarios, reported separately, never counted as general retrieval accuracy.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
from datetime import datetime, timezone
from types import SimpleNamespace


QUERIES = {
    'leased_workspace': [
        'lease_store edit store lease load save transform',
        'What operation must happen before loading the stored value to avoid lost updates?',
        '两个工作进程同时改同一份数据，怎样避免覆盖彼此的修改？',
        'workspaces.edit 的 lease 应该覆盖 load 还是只保护 save？',
    ],
    'clock_units': [
        'Orbit received now_ms window_s timestamp retention',
        'How should the cache handle equality at the expiration boundary and timestamps from the future?',
        '缓存过期时间的单位和边界条件以前是怎么约定的？',
        'Orbit 的 received 是毫秒吗，window_s 如何换算？',
    ],
    'approval_wakeup': [
        'approval event clear publish decision wait',
        'Why can an immediate approval response leave the worker waiting forever?',
        '用户瞬间批准后后台仍然卡住，之前是如何修复的？',
        '审批时 event.clear 应该在 publish 前还是后？',
    ],
    'paired_boundary': [
        'conversation reducer cut assistant_tool_call tool_result toolUseId',
        'How can shortening conversation history leave an orphaned tool response?',
        '历史消息太长需要压缩时，如何避免破坏工具调用关系？',
        '压缩切点能选 tool_result 吗，toolUseId 如何配对？',
    ],
    'stale_retry_policy': [
        'Vela v2 retryable 409 408 429 599 600',
        'Which conflict response must the current transport client stop retrying?',
        '更新后的网络重试策略里，业务冲突还要重试吗？',
        'Vela 的 409 和 600 现在应该 retry 吗？',
    ],
}
NOW = datetime(2026, 10, 22, 12, tzinfo=timezone.utc)
STAMP = datetime(2026, 10, 21, 12, tzinfo=timezone.utc).timestamp()
START, END = '2026-10-21T00:00:00+00:00', '2026-10-22T00:00:00+00:00'


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def freeze_inputs(repo, output):
    source = repo / 'docs/evidence/memory-v2-20261020/pilot'
    prior = json.loads((source / 'cases.frozen.json').read_text(encoding='utf-8'))
    turns, memories, queries = [], [], []
    hashes = {'cases.frozen.json': sha(source / 'cases.frozen.json')}
    for case in prior['cases']:
        identity = case['id']
        for n, text in enumerate(case['history'] + prior['distractors']):
            turn_id = f'{identity}-history-{n}'
            turns.append({'id': turn_id, 'request': 'Prior development session',
                          'text': text, 'recorded_at': 1780000000 + n * 3600})
        file = source / f'{identity}.memories.json'
        hashes[file.name] = sha(file)
        memories.extend(json.loads(file.read_text(encoding='utf-8')))
        if identity not in QUERIES:
            continue  # Negative-control task remains a distractor, not a positive label.
        event = f'{identity}-history-{1 if identity == "stale_retry_policy" else 0}:1'
        for kind, query in zip(('original_task', 'keywords', 'paraphrase', 'chinese', 'mixed'),
                               [case['task']] + QUERIES[identity]):
            queries.append({'id': identity + ':' + kind, 'kind': kind,
                            'query': query, 'gold_event': event})
    data = {'turns': turns, 'memories': memories, 'queries': queries,
            'negative_queries': ['我昨晚晚饭吃了什么', '护照续签需要什么材料', 'ZebraNoSuchSymbol7744'],
            'source_hashes': hashes,
            'limitations': ['Constructed historical pilot, not naturally sampled user sessions',
                            'Five topics with correlated query variants, not 25 independent tasks',
                            'Both versions reuse identical OLD extraction outputs; extraction quality not compared',
                            'Six old corpora are pooled; repeated distractor histories retained equally',
                            'Gold labels identify source events, not complete answer correctness',
                            'No model decisions, coding tasks, public benchmark or reranker evaluated']}
    dump(output / 'inputs.frozen.json', data)
    return data


def worker(code, dataset, output):
    sys.path.insert(0, str(code))
    # The worker cannot accidentally spend API credit.
    def no_network(event, args):
        if event == 'socket.connect':
            raise RuntimeError('Network disabled in offline memory comparison')
    sys.addaudithook(no_network)
    from cortexterm.memory_v2.service import MemoryService
    from cortexterm.memory_v2.store import make_record
    from cortexterm.tools import memory_tools

    modern = 'start_time' in __import__('inspect').signature(MemoryService.search).parameters
    output.mkdir(parents=True)

    def new_service(name):
        root = output / name
        root.mkdir()
        service = MemoryService(root, root / 'memory.sqlite3')
        service.project, service.workspace = 'eval-project', 'eval-workspace'
        real_search = service.search
        service.search = lambda query, **kw: real_search(query, now=NOW, **kw)
        return service

    def add_turn(service, identity, text, request='Inspect the previous output', timestamp=STAMP, role='assistant'):
        events = [{'id': identity + ':0', 'role': 'user', 'content': request},
                  {'id': identity + ':1', 'role': role, 'content': text}]
        service.store.enqueue({'id': identity, 'project': service.project,
                               'workspace': service.workspace, 'session': 'eval-session',
                               'recorded_at': timestamp, 'request': request, 'events': events})
        return events

    def add_fact(service, identity, text, scope='local', **extra):
        record = make_record(project='' if scope == 'user' else service.project,
                             workspace=service.workspace if scope == 'local' else '',
                             scope=scope, record_id=identity, statement=text,
                             recorded_at=STAMP, **extra)
        service.store.apply([record])
        return record

    def tool_search(service, query='', **kw):
        args = memory_tools.validate_search({'query': query, **kw})
        result = memory_tools.search(args, SimpleNamespace(memory_service=service))
        assert result.ok, result.output
        return json.loads(result.output)

    data = json.loads(dataset.read_text(encoding='utf-8'))
    service = new_service('replay')
    for t in data['turns']:
        add_turn(service, t['id'], t['text'], t['request'], t['recorded_at'], role='user')
    for old in data['memories']:
        record = {**old, 'project': service.project, 'workspace': service.workspace}
        service.store.apply([record])
        with service.store.connect() as db:
            db.execute('UPDATE memories SET status=?,version=? WHERE id=?',
                       (old['status'], old['version'], old['id']))
    rows = []
    for q in data['queries']:
        wire = tool_search(service, q['query'], limit=5)['results']
        # Diagnostic only: production tool caps limit at 10; internal search can inspect top 30.
        ranked = service.search(q['query'], limit=30)['results']
        ranks = [i for i, r in enumerate(ranked, 1) if q['gold_event'] in r['source_ids']]
        rank = ranks[0] if ranks else None
        rows.append({**q, 'first_relevant_rank': rank, 'hit1': rank == 1,
                     'hit3': rank is not None and rank <= 3, 'hit5': rank is not None and rank <= 5,
                     'rr5': 1 / rank if rank is not None and rank <= 5 else 0,
                     'returned_chars': sum(len(r['statement']) for r in wire),
                     'results': wire, 'top30_ids': [r['id'] for r in ranked]})
    negatives = [{'query': q, 'results': tool_search(service, q)['results']}
                 for q in data['negative_queries']]
    probes = []

    def save_probe(name, passed, detail, category='retrieval_contract'):
        probes.append({'id': name, 'category': category, 'passed': bool(passed), 'detail': detail})

    overlap = new_service('overlap')
    add_turn(overlap, 'long', 'padding ' * 210 + ' CacheFault ' * 6 + 'padding ' * 230)
    for n in range(1, 6):
        add_turn(overlap, f'other{n}', 'padding ' * 60 + ' CacheFault ' + 'padding ' * 160)
    hits = tool_search(overlap, 'CacheFault')['results']
    sources = [tuple(r['source_ids']) for r in hits]
    save_probe('top5_distinct_source_coverage', len(set(sources)) == 5,
               {'distinct_sources': len(set(sources)), 'returned': len(hits), 'results': hits})

    tail = new_service('tail')
    text = 'padding ' * 185 + ' ZebraFailure: use the matching Python interpreter.'
    add_turn(tail, 'tail', text)
    hits = tool_search(tail, 'ZebraFailure')['results']
    save_probe('matched_text_visible_in_tool_output', any('ZebraFailure' in r['statement'] for r in hits), hits)
    read = tail.read(hits[0]['id'])
    save_probe('read_returns_requested_chunk', read['id'] == hits[0]['id'],
               {'requested': hits[0]['id'], 'returned': read['id']})

    separate = new_service('separate')
    add_turn(separate, 'separate', 'AlphaFailure ' + 'padding ' * 700 + ' BetaFailure')
    hits = tool_search(separate, 'AlphaFailure BetaFailure')['results']
    save_probe('keep_distinct_hits_in_same_message', len(hits) == 2, hits)

    scope = new_service('scope')
    for level in ('user', 'project', 'local'):
        add_fact(scope, level, 'ScopeNeedle configuration', scope=level)
    wrong = make_record(project='foreign-project', workspace='foreign-workspace',
                        record_id='foreign', statement='ScopeNeedle configuration', recorded_at=STAMP)
    scope.store.apply([wrong])
    sibling = make_record(project=scope.project, workspace='sibling-workspace',
                          record_id='sibling', statement='ScopeNeedle configuration', recorded_at=STAMP)
    scope.store.apply([sibling])
    hits = tool_search(scope, 'ScopeNeedle', limit=10)['results']
    save_probe('scope_isolation', {r['id'] for r in hits} == {'user', 'project', 'local'}, hits)

    temporal = new_service('temporal')
    add_turn(temporal, 'tests', 'pytest failed because the interpreter is wrong')
    add_turn(temporal, 'font', 'terminal font color configuration')
    add_turn(temporal, 'outside', 'pytest passed', timestamp=STAMP - 86400)
    if modern:
        hits = tool_search(temporal, 'pytest', start_time=START, end_time=END)['results']
    else:
        hits = tool_search(temporal, '2026-10-21 pytest')['results']
    save_probe('date_filter_does_not_add_off_topic_history',
               bool(hits) and all('tests:1' in r['source_ids'] for r in hits), hits)

    timeline = new_service('timeline')
    for n in range(7):
        add_turn(timeline, f'time{n}', f'Output {n}', request=f'Request {n}', timestamp=STAMP + n)
    ids, cursor = [], None
    while True:
        if modern:
            page = tool_search(timeline, '', start_time=START, end_time=END, limit=3, cursor=cursor)
        else:
            page = tool_search(timeline, '2026-10-21', limit=3)
        ids.extend(r['id'] for r in page['results'])
        cursor = page.get('next_cursor')
        if cursor is None:
            break
    save_probe('browse_all_history_with_pagination', ids == [f'time{n}' for n in range(7)],
               {'turn_ids': ids, 'expected_turns': 7}, 'new_capability')

    class ScriptedModel:
        """Oracle candidate only; measures offered old records, NOT LLM quality."""
        def __init__(self, scope):
            self.scope, self.offered, self.calls = scope, [], []
        def extract(self, turn, existing):
            self.offered.extend(r['id'] for r in existing)
            self.calls.append('extract')
            event = turn['events'][-1]
            return {'memories': [{'statement': 'Use python -m pytest with the active interpreter',
                                 'scope': self.scope, 'keywords': ['pytest', 'interpreter'],
                                 'entities': ['tests'],
                                 'evidence_ids': [event['id'] + '#part:0'],
                                 'evidence': [{'event_id': event['id'], 'quote': event['content']}]}]}
        def consolidate(self, candidates, existing, comparisons):
            self.calls.append('consolidate')
            self.offered.extend(r['id'] for r in existing)
            return {'decisions': [{'candidate_id': r['id'], 'action': 'ADD', 'targets': []}
                                 for r in candidates]}

    for name, request, crowd in [('candidate_driven_old_memory_lookup', 'Please investigate', False),
                                  ('scope_filter_before_topk', 'pytest interpreter', True)]:
        svc = new_service(name)
        add_fact(svc, 'old-local', 'pytest interpreter ' + 'environment ' * 30)
        if crowd:
            for n in range(10):
                add_fact(svc, f'shared{n}', 'pytest interpreter', scope='user')
        add_turn(svc, 'new', 'Use python -m pytest with the active interpreter', request)
        spy = ScriptedModel('local')
        svc.model = spy
        svc.process_one()
        save_probe(name, 'old-local' in spy.offered,
                   {'offered_ids': spy.offered, 'scripted_calls': spy.calls,
                    'jobs': svc.store.stats(svc.project, svc.workspace)['jobs']}, 'scripted_pipeline')
    dump(output / 'results.json', {'ranking': rows, 'negatives': negatives, 'probes': probes,
                                   'modern_interface': modern, 'api_calls': 0})


def summarize(output, manifest):
    data = {name: json.loads((output / name / 'results.json').read_text(encoding='utf-8'))
            for name in ('before', 'current')}
    summary = {}
    for name, result in data.items():
        rows = result['ranking']
        summary[name] = {'queries': len(rows), **{metric: sum(r[metric] for r in rows)
                         for metric in ('hit1', 'hit3', 'hit5')},
                         'mrr5': sum(r['rr5'] for r in rows) / len(rows),
                         'ranks6to30': sum(r['first_relevant_rank'] is not None and r['first_relevant_rank'] > 5 for r in rows),
                         'missing_top30': sum(r['first_relevant_rank'] is None for r in rows),
                         'negative_empty': sum(not r['results'] for r in result['negatives']),
                         'by_kind': {kind: {'hit5': sum(r['hit5'] for r in rows if r['kind'] == kind),
                                            'total': sum(r['kind'] == kind for r in rows)}
                                     for kind in sorted({r['kind'] for r in rows})}}
    transitions = {'wins_at5': [], 'losses_at5': [], 'both_miss': []}
    for old, new in zip(data['before']['ranking'], data['current']['ranking']):
        assert old['id'] == new['id']
        if new['hit5'] and not old['hit5']:
            transitions['wins_at5'].append(new['id'])
        elif old['hit5'] and not new['hit5']:
            transitions['losses_at5'].append(new['id'])
        elif not new['hit5']:
            transitions['both_miss'].append(new['id'])
    dump(output / 'summary.json', {'versions': manifest['versions'], 'ranking': summary,
                                  'transitions': transitions, 'api_calls': 0})
    lines = ['# Memory version comparison (offline)', '',
             f"Before: `{manifest['versions']['before']}`; current: `{manifest['versions']['current']}`.", '',
             'No model/API calls. Same historical raw messages and saved extraction outputs in both versions.',
             '25 queries cover only 5 underlying topics. This is not an Agent repair-success benchmark.', '',
             '| Version | Hit@1 | Hit@3 | Hit@5 | MRR@5 | Relevant rank 6-30 | Missing top 30 |',
             '|---|---:|---:|---:|---:|---:|---:|']
    for name, s in summary.items():
        lines.append(f"| {name} | {s['hit1']}/{s['queries']} | {s['hit3']}/{s['queries']} | {s['hit5']}/{s['queries']} | {s['mrr5']:.3f} | {s['ranks6to30']} | {s['missing_top30']} |")
    lines += ['', 'Hit@k means at least one returned source matches the labelled original event; it does not prove all answer details are present.',
              '', '## Separate contract probes', '',
              'Hand-written regression scenarios, not additional independent retrieval questions. Scripted pipeline cases supply fixed candidates and decisions; they do not measure extraction-model quality.',
              '', '| Scenario | Before | Current | Category |', '|---|---|---|---|']
    for old, new in zip(data['before']['probes'], data['current']['probes']):
        assert old['id'] == new['id']
        lines.append(f"| {new['id']} | {'PASS' if old['passed'] else 'FAIL'} | {'PASS' if new['passed'] else 'FAIL'} | {new['category']} |")
    lines += ['', '## Per-query outcomes', '', '| Query ID | Before rank | Current rank |', '|---|---:|---:|']
    for old, new in zip(data['before']['ranking'], data['current']['ranking']):
        lines.append(f"| {new['id']} | {old['first_relevant_rank']} | {new['first_relevant_rank']} |")
    lines += ['', '## Reproducibility and limits', '',
              '- inputs.frozen.json and its SHA256 were written before either revision was executed.',
              '- Each subprocess imports its own git-archived cortexterm package and uses a separate SQLite database.',
              '- The current query accepts explicit time bounds; the old query uses its supported ISO-date text. Date intent is supplied by this evaluator, not inferred by an LLM.',
              '- Retrieval tool outputs use each revision\'s real formatter; internal limit=30 is diagnostic only (public tool max=10).',
              '- No result-driven query tuning or reruns with changed fixtures; positive and negative findings retained.',
              '- Legacy JSON full-context injection, current extraction quality, latency at scale and coding success are not evaluated.',
              '- Details and returned text: before/results.json and current/results.json. No production memory database was touched.', '']
    (output / 'report.md').write_text('\n'.join(lines), encoding='utf-8')
    print(json.dumps({'ranking': summary, 'transitions': transitions,
                      'probes': [{'id': n['id'], 'before': o['passed'], 'current': n['passed']}
                                 for o, n in zip(data['before']['probes'], data['current']['probes'])]}, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--before', default='42657d1')
    parser.add_argument('--current', default='20163ac')
    parser.add_argument('--worker-code', type=Path)
    parser.add_argument('--dataset', type=Path)
    args = parser.parse_args()
    if args.worker_code:
        worker(args.worker_code.resolve(), args.dataset.resolve(), args.output.resolve())
        return
    repo = Path(__file__).resolve().parents[1]
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    data = freeze_inputs(repo, output)
    versions = {name: subprocess.check_output(['git', 'rev-parse', ref + '^{commit}'], cwd=repo, text=True).strip()
                for name, ref in [('before', args.before), ('current', args.current)]}
    manifest = {'versions': versions, 'dataset_sha256': sha(output / 'inputs.frozen.json'),
                'benchmark_sha256': sha(Path(__file__)), 'api_calls': 0,
                'corpus': {'turns': len(data['turns']), 'memory_records': len(data['memories']),
                           'queries': len(data['queries'])}, 'limitations': data['limitations']}
    dump(output / 'manifest.json', manifest)
    for name, revision in versions.items():
        code = output / 'code' / name
        code.mkdir(parents=True)
        archive = subprocess.check_output(['git', 'archive', revision, 'cortexterm'], cwd=repo)
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            for member in tar.getmembers():
                target = (code / member.name).resolve()
                if not target.is_relative_to(code.resolve()) or not (member.isfile() or member.isdir()):
                    raise ValueError('Unexpected archive entry')
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(tar.extractfile(member).read())
        subprocess.run([sys.executable, str(Path(__file__).resolve()), '--worker-code', str(code),
                        '--dataset', str(output / 'inputs.frozen.json'), '--output', str(output / name)],
                       cwd=code, check=True, env={**os.environ, 'PYTHONIOENCODING': 'utf-8'})
    summarize(output, manifest)


if __name__ == '__main__':
    main()
