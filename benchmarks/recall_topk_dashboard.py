"""Loopback read-only progress and results for the fixed Top-K answer experiment."""
import argparse
from collections import defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

HTML = '''<!doctype html><html lang="zh"><meta charset="utf-8"><title>Top-K 检索与回答评测</title>
<style>body{margin:0;background:#10151e;color:#e4eaf3;font:15px system-ui;line-height:1.6}main{max-width:1100px;margin:40px auto;padding:0 24px}h1{font-size:28px;margin-bottom:4px}.muted{color:#9cacc0}.cards{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin:24px 0}.card{background:#1a2433;border:1px solid #2e3e54;border-radius:12px;padding:18px}.value{font-size:27px;color:#89d9bf}.bar{height:12px;background:#273449;border-radius:8px;overflow:hidden}.bar div{background:#65d3b2;height:100%}table{width:100%;border-collapse:collapse;margin-top:18px}th,td{text-align:left;padding:11px;border-bottom:1px solid #2b394c}th{color:#aebed4}.group{background:#18212e}a{color:#89d9bf}pre{white-space:pre-wrap;background:#1a2433;padding:16px;border-radius:10px}details{margin-top:22px}input,button{background:#1a2433;border:1px solid #405774;padding:9px;color:#e4eaf3;border-radius:5px}input{width:310px}button{cursor:pointer}#case{overflow:auto}</style>
<main><div class="muted">CortexTerm · LongMemEval_S · 378 道可回答题</div><h1>Top-K 检索与回答评测</h1>
<p class="muted">同一份 Top-10 排名 → 截取 2 / 5 / 10 条。回答只看检索片段；裁判只看问题、标准答案与回答。</p>
<div class="cards"><div class="card">回答请求<div class="value" id="answers">—</div></div><div class="card">裁判请求<div class="value" id="judges">—</div></div><div class="card">已用 token<div class="value" id="tokens">—</div></div><div class="card">空闲时段估算费用<div class="value" id="cost">—</div></div></div>
<p id="state">准备中</p><div class="bar"><div id="bar" style="width:0"></div></div><p class="muted" id="extra"></p>
<table><thead><tr><th>方法</th><th>Top-K</th><th>消息召回率</th><th>回答正确率</th><th>已评分 / 总题数</th><th>平均输入 / 输出 token</th></tr></thead><tbody id="body"></tbody></table>
<p class="muted">回答正确率由 DeepSeek V4.1 Flash 按 LongMemEval 官方提示词判定，非人工标注；未完成前只是进度，不能作为最终结论。消息召回按来源消息计分。</p>
<details><summary>查看单题回答与依据</summary><p><input id="qid" placeholder="输入 question_id"><button onclick="showCase()">查看</button></p><pre id="case"></pre></details>
<details><summary>执行信息与错误</summary><pre id="errors"></pre></details><p><a href="/report">实验报告</a> · <a href="/manifest">冻结配置与成本预估</a></p></main>
<script>const names={bm25:'BM25',e5:'E5',bm25_e5_rrf:'BM25 + E5 / RRF'};const $=id=>document.getElementById(id);const pct=x=>x==null?'—':(x*100).toFixed(2)+'%';const num=x=>Math.round(x||0).toLocaleString();async function refresh(){try{let d=await(await fetch('/api/status')).json(),p=d.progress,u=p.usage||{};$('answers').textContent=`${num(p.answer_done)} / ${num(p.answer_total)}`;$('judges').textContent=`${num(p.judge_done)} / ${p.judge_total?num(p.judge_total):'待回答完成'}`;$('tokens').textContent=num((u.prompt_tokens||0)+(u.completion_tokens||0));$('cost').textContent='¥ '+(u.cost_cny_offpeak||0).toFixed(3);$('state').textContent=`状态：${p.state||'prepared'} · 阶段：${p.phase||'准备'} · 并发 ${p.workers||32}`;$('bar').style.width=(100*(p.phase_done||0)/Math.max(p.phase_total||1,1))+'%';$('extra').textContent=`输入 ${num(u.prompt_tokens)} · 输出 ${num(u.completion_tokens)} · 缓存命中 ${num(u.cache_hit_tokens)} · API ${num(u.calls)} 次 · 重试 ${num(u.retries)} 次 · 本段运行 ${Math.round((p.elapsed_seconds||0)/60)} 分钟`;$('body').innerHTML=d.groups.map(r=>`<tr class="${r.arm==='bm25_e5_rrf'?'group':''}"><td>${names[r.arm]}</td><td>${r.k}</td><td>${pct(r.recall)}</td><td>${pct(r.accuracy)}</td><td>${r.scored} / ${r.n}</td><td>${r.input==null?'—':num(r.input)+' / '+num(r.output)}</td></tr>`).join('');$('errors').textContent=JSON.stringify(p.errors||[],null,2);if(!$('qid').value)$('qid').value=d.example_id||''}catch(e){$('state').textContent='刷新失败：'+e.message}}async function showCase(){let r=await fetch('/api/case?id='+encodeURIComponent($('qid').value));$('case').textContent=JSON.stringify(await r.json(),null,2)}refresh();setInterval(refresh,4000);</script></html>'''


def read(path, default=None):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def rows(path):
    if not path.exists():
        return {}
    result = {}
    for line in path.read_text(encoding='utf-8').split('\n'):
        try:
            r = json.loads(line)
            result[r['id']] = r
        except json.JSONDecodeError:
            pass
    return result


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--folder', type=Path, default=Path('artifacts/recall-topk-qa-20261101'))
    p.add_argument('--port', type=int, default=8766)
    args = p.parse_args()
    folder = args.folder.resolve()
    prepared = read(folder / 'prepared.json')

    def snapshot(qid=None):
        answers = rows(folder / 'answers.jsonl')
        judges = rows(folder / 'judgements.jsonl')
        mapping = read(folder / 'judge-map.json', {})
        groups = defaultdict(list)
        cases = []
        for t in prepared['trials']:
            a = answers.get(t['job_id'])
            j = judges.get(mapping.get(t['job_id']))
            correct = j['text'].strip().lower().rstrip('.!') == 'yes' if j else None
            groups[t['arm'], t['k']].append((t, a, correct))
            if qid == t['question_id']:
                cases.append({'arm': t['arm'], 'k': t['k'], 'recall': t['recall'],
                              'correct': correct, 'answer': a['text'] if a else None, 'hits': t['hits']})
        if qid:
            return {'question_id': qid, **prepared['cases'].get(qid, {}), 'results': cases}
        items = []
        for (arm, k), g in groups.items():
            scored = [v[2] for v in g if v[2] is not None]
            usage = [v[1]['usage'] for v in g if v[1]]
            items.append({'arm': arm, 'k': k, 'n': len(g), 'scored': len(scored),
                          'recall': sum(v[0]['recall'] for v in g)/len(g),
                          'accuracy': sum(scored)/len(scored) if scored else None,
                          'input': sum(v['prompt_tokens'] for v in usage)/len(usage) if usage else None,
                          'output': sum(v['completion_tokens'] for v in usage)/len(usage) if usage else None})
        return {'groups': items, 'example_id': next(iter(prepared['cases'])),
                'progress': read(folder / 'progress.json', {'state':'prepared','answer_total':len(prepared['jobs'])})}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            url = urlsplit(self.path)
            if url.path == '/':
                data, mime = HTML.encode(), 'text/html; charset=utf-8'
            elif url.path == '/api/status':
                data, mime = json.dumps(snapshot(), ensure_ascii=False).encode(), 'application/json'
            elif url.path == '/api/case':
                data, mime = json.dumps(snapshot(parse_qs(url.query).get('id',[''])[0]), ensure_ascii=False).encode(), 'application/json'
            elif url.path in ('/report', '/manifest'):
                path = folder / ('report.md' if url.path == '/report' else 'manifest.json')
                data, mime = (path.read_bytes() if path.exists() else b'Pending'), 'text/plain; charset=utf-8'
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header('Content-Type', mime)
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    print(f'Progress: http://127.0.0.1:{args.port}/', flush=True)
    ThreadingHTTPServer(('127.0.0.1', args.port), Handler).serve_forever()


if __name__ == '__main__':
    main()
