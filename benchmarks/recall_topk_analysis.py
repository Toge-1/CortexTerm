"""Build final artifacts from completed API results without additional model calls."""
from collections import Counter, defaultdict
from datetime import datetime
import hashlib
import json
from pathlib import Path
import statistics

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / 'artifacts/recall-topk-qa-20261101'


def read(name):
    return json.loads((FOLDER / name).read_text(encoding='utf-8'))


def rows(name):
    with (FOLDER / name).open(encoding='utf-8') as stream:
        return [json.loads(line) for line in stream if line.strip()]


def main():
    summary, progress, prepared = read('summary.json'), read('progress.json'), read('prepared.json')
    results, calls = rows('results.jsonl'), rows('api-calls.jsonl')
    assert progress['state'] == 'complete' and not progress['errors']
    assert len(results) == 3402 and all(r['correct'] is not None for r in results)
    assert all(g['n'] == g['scored'] == 378 and g['truncated_answers'] == 0 for g in summary['groups'])
    assert all(call.get('ok') or call.get('status_code') == 429 for call in calls)
    groups = {(g['arm'], g['k']): g for g in summary['groups']}
    lookup = {(r['question_id'], r['arm'], r['k']): r for r in results}
    for qid in prepared['cases']:
        for arm in ('bm25', 'e5', 'bm25_e5_rrf'):
            assert lookup[qid, arm, 2]['hits'] == lookup[qid, arm, 10]['hits'][:2]
            assert lookup[qid, arm, 5]['hits'] == lookup[qid, arm, 10]['hits'][:5]

    events = []
    for c in calls:
        start = datetime.fromisoformat(c['started_at']).timestamp()
        events.extend([(start, 1), (start + c['latency_seconds'], -1)])
    current, peak = 0, 0
    for _, delta in sorted(events):
        current += delta
        peak = max(current, peak)
    efficiency = {'observed_max_in_flight': peak,
                  'full_run_seconds_excluding_initial_pilot': progress['elapsed_seconds'],
                  'cumulative_request_latency_seconds': sum(c['latency_seconds'] for c in calls),
                  'api_calls': len(calls), 'answer_calls': sum(c['stage'] == 'answer' for c in calls),
                  'judge_calls': sum(c['stage'] == 'judge' for c in calls),
                  'retries': sum(c['attempt'] > 1 for c in calls),
                  'median_api_seconds': statistics.median(c['latency_seconds'] for c in calls)}
    phase_usage = {}
    for stage in ('answer', 'judge'):
        selected = [c for c in calls if c['stage'] == stage]
        phase_usage[stage] = {'calls': len(selected),
                             'input_tokens': sum(c.get('usage', {}).get('prompt_tokens', 0) for c in selected),
                             'cache_hit_tokens': sum(c.get('usage', {}).get('prompt_cache_hit_tokens', 0) for c in selected),
                             'output_tokens': sum(c.get('usage', {}).get('completion_tokens', 0) for c in selected),
                             'offpeak_cny': sum(c.get('cost_cny_offpeak', 0) for c in selected)}
    details = {'efficiency': efficiency, 'phase_usage': phase_usage, 'fusion_by_question_type': []}
    by_type = defaultdict(list)
    for r in results:
        if r['arm'] == 'bm25_e5_rrf':
            by_type[prepared['cases'][r['question_id']]['question_type'], r['k']].append(r)
    for (kind, k), group in sorted(by_type.items()):
        details['fusion_by_question_type'].append({'type': kind, 'k': k, 'n': len(group),
            'recall': statistics.mean(r['recall'] for r in group), 'accuracy': statistics.mean(r['correct'] for r in group)})
    examples = {}
    for name, a, b in [('fusion_5_correct_10_wrong', ('bm25_e5_rrf', 5), ('bm25_e5_rrf', 10)),
                       ('fusion_10_correct_5_wrong', ('bm25_e5_rrf', 10), ('bm25_e5_rrf', 5)),
                       ('fusion5_correct_bm25_wrong', ('bm25_e5_rrf', 5), ('bm25', 5))]:
        ids = [qid for qid in prepared['cases'] if lookup[qid, *a]['correct'] and not lookup[qid, *b]['correct']]
        ids.sort(key=lambda q: hashlib.sha256(('audit:' + q).encode()).hexdigest())
        examples[name] = [{'question_id': qid, **prepared['cases'][qid],
                          'correct_arm': {'arm': a, 'answer': lookup[qid, *a]['answer']},
                          'wrong_arm': {'arm': b, 'answer': lookup[qid, *b]['answer']}}
                         for qid in ids[:3]]
    (FOLDER / 'analysis.json').write_text(json.dumps(details, ensure_ascii=False, indent=2), encoding='utf-8')
    (FOLDER / 'audit-examples.json').write_text(json.dumps(examples, ensure_ascii=False, indent=2), encoding='utf-8')

    plt.rcParams.update({'font.family': 'DejaVu Sans', 'font.size': 11, 'axes.spines.top': False,
                         'axes.spines.right': False, 'figure.facecolor': 'white'})
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.6), constrained_layout=True)
    colors = {'bm25': '#667085', 'e5': '#3676bd', 'bm25_e5_rrf': '#168568'}
    names = {'bm25': 'BM25', 'e5': 'E5', 'bm25_e5_rrf': 'BM25 + E5 / RRF'}
    for ax, metric, title in zip(axes, ('recall', 'accuracy'), ('Source-message recall', 'Answer correctness (DeepSeek judge)')):
        for arm in colors:
            values = [groups[arm, k][metric] for k in (2, 5, 10)]
            ax.plot((2, 5, 10), values, marker='o', linewidth=2.5 if arm == 'bm25_e5_rrf' else 1.8,
                    color=colors[arm], label=names[arm])
            if arm == 'bm25_e5_rrf':
                for k, value in zip((2, 5, 10), values):
                    ax.annotate(f'{value:.1%}', (k, value), xytext=(0, 11), textcoords='offset points',
                                ha='center', color=colors[arm], weight='bold')
        ax.set_title(title, pad=18)
        ax.set_xticks((2, 5, 10))
        ax.set_xlabel('Top-K (prefix of the same Top-10 ranking)')
        ax.set_ylim(.35, .95)
        ax.yaxis.set_major_formatter(PercentFormatter(1))
        ax.grid(axis='y', alpha=.18)
        ax.legend(loc='lower right', frameon=False, fontsize=9)
    fig.suptitle('LongMemEval_S · 378 answerable questions', fontsize=15, weight='bold')
    fig.savefig(FOLDER / 'topk-comparison.png', dpi=180)
    fig.savefig(FOLDER / 'topk-comparison.svg')
    plt.close(fig)

    lines = ['# Top-K 检索召回与回答正确率评测', '',
             '日期：2026-11-01。378 道可回答题，三种检索方法，每题固定 Top-10 后截取 2/5/10 条。', '',
             '| 方法 | Top-K | 消息级召回率 | 回答正确率 | 答对题数 | 平均回答输入 / 输出 token |',
             '|---|---:|---:|---:|---:|---:|']
    for arm in colors:
        for k in (2, 5, 10):
            g = groups[arm, k]
            lines.append(f"| {names[arm]} | {k} | {g['recall']:.2%} | {g['accuracy']:.2%} | {g['correct']}/378 | {g['mean_input_tokens']:.1f} / {g['mean_output_tokens']:.1f} |")
    lines += ['', '![比较图](topk-comparison.png)', '', '## 如何解释默认 K', '',
              '召回率随着嵌套前缀扩大只能保持或增加；回答正确率还受到证据完整性、干扰内容与回答模型能力影响。应同时比较准确率与 token，不预设 K=5 必须最好。', '']
    for lo, hi in ((2, 5), (5, 10)):
        comparison = summary['paired'][f'bm25_e5_rrf:{hi}-{lo}']
        lower, upper = comparison['bootstrap95']
        lines.append(f"- 融合检索 K={hi} 对比 K={lo}：回答正确率差 {comparison['delta']*100:+.2f} 个百分点；{comparison['better']} 题由错变对，{comparison['worse']} 题由对变错，{comparison['tied']} 题不变。逐题配对 bootstrap 95% 区间 [{lower*100:+.2f}, {upper*100:+.2f}] 个百分点。")
    lines += ['', '## 真实 API 用量与并行效率', '',
              '| 阶段 | API 次数 | 输入 token | 其中缓存命中 | 输出 token | 按空闲价格估算 |',
              '|---|---:|---:|---:|---:|---:|']
    for stage, label in (('answer', '回答'), ('judge', '评分')):
        u = phase_usage[stage]
        lines.append(f"| {label} | {u['calls']:,} | {u['input_tokens']:,} | {u['cache_hit_tokens']:,} | {u['output_tokens']:,} | ¥{u['offpeak_cny']:.4f} |")
    lines += ['', f"累计费用估算 ¥{summary['usage']['cost_cny_offpeak']:.4f}（服务端 usage × 官方周末价格，非账户账单读取）。",
              f"实测最多 {peak} 个同时在途请求；全量续跑耗时 {progress['elapsed_seconds']:.1f} 秒，另有先前 9 请求小批验证。API 请求 {len(calls)} 次，其中成功 {sum(bool(c.get('ok')) for c in calls)} 次，重试 {efficiency['retries']} 次。",
              '3,402 个逻辑回答条件合并为 3,135 个不同输入请求；评分对完全相同的问题、标准答案与回答复用结果。复用不会把不同证据上下文的请求合并。', '',
              '## 口径与边界', '',
              '- 回答和裁判均为 DeepSeek V4.1 Flash，关闭思考，temperature=0。裁判使用 LongMemEval 官方各题型评分提示词，不见检索方法和 K；这不是 GPT-4o 官方成绩，也不是人工正确率。',
              '- 消息级召回只要求片段来自正确消息；回答模型只能看到片段原文，不能看到整条来源消息、标准答案或 gold 标签。',
              '- 没有缺失评分、空回答或被 max_tokens 截断的回答。',
              '- 400 个既有留出题中排除 22 道不可回答题，本轮不评估拒答能力。',
              '- 本轮融合 Top-5 为 75.0%；之前是 74.7134%。旧评测的 K=5 候选池为 20，本轮固定使用 K=10 候选池 30，再截取前五，不能混用两个口径。',
              '- 既有留出集已用于前次检索分析；据此选择 K 属于回顾性调参，应在新数据上验证。配对区间未校正多重比较。',
              '- 只评估原文记忆检索与基于片段回答；不代表后台经验提取、作用域选择或 Coding Agent 修复率的提升。', '',
              '## 文件', '',
              '- `manifest.json`：冻结参数、数据与评分源码哈希、跑前成本估算。',
              '- `prepared.json`：每道题的固定片段、逻辑条件、实际回答请求。',
              '- `answers.jsonl` / `judgements.jsonl` / `api-calls.jsonl`：原始回复、裁判输出、真实 usage 与耗时。',
              '- `results.jsonl`：3,402 个逐题条件的检索依据、答案、评分。',
              '- `analysis.json`：分题型结果、各阶段用量与实测并发。',
              '- `audit-examples.json`：按固定哈希抽取的不同 K 胜负样例，供人工审阅。',
              '- `protocol.md`：完整实验协议与局限。', '',
              '价格来源：https://api-docs.deepseek.com/zh-cn/quick_start/pricing/ ；官方评分源码：https://github.com/xiaowu0162/LongMemEval/blob/main/src/evaluation/evaluate_qa.py']
    (FOLDER / 'report.zh-CN.md').write_text('\n'.join(lines), encoding='utf-8')
    print(json.dumps({'groups': summary['groups'], 'fusion_paired': {k:v for k,v in summary['paired'].items() if k.startswith('bm25_e5_rrf:')},
                      'efficiency': efficiency, 'phase_usage': phase_usage}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
