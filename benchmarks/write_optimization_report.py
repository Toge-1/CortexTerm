"""Render the saved experiment evidence without rerunning tests or API calls."""
from pathlib import Path
from datetime import datetime, timezone
import hashlib
import html
import json
import subprocess
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "artifacts/optimization_20261017"


def main():
    data = json.loads((OUT / "measurements.json").read_text(encoding="utf-8"))
    live = json.loads((OUT / "navigation-live.json").read_text(encoding="utf-8"))["results"]
    live += json.loads((OUT / "navigation-clarified.json").read_text(encoding="utf-8"))["results"]
    arms = {}
    for arm in ["before", "clarified", "after"]:
        rows = [r for r in live if r["arm"] == arm]
        arms[arm] = {"completed_correctly": sum(r["correct"] for r in rows), "tasks": len(rows),
            "model_rounds": sum(len(r["usage"]) for r in rows), "tool_calls": sum(len(r["tools"]) for r in rows),
            "task_seconds_sum": sum(r["wall_seconds"] for r in rows),
            "returned_chars": sum(t["output_chars"] for r in rows for t in r["tools"]),
            "usage": {k: sum(u["usage"].get(k, 0) for r in rows for u in r["usage"])
                      for k in ["input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens"]}}
    samples = data["navigation"]["samples"]
    nav = {k: sum(s[k] for s in samples) for k in ["before_calls", "max_page_calls", "after_calls", "before_output_chars", "max_page_output_chars", "after_output_chars"]}
    sources = ["cortexterm/mcp.py", "cortexterm/tools/read_file.py", "cortexterm/tools/grep_files.py", "cortexterm/tui/transcript.py", "cortexterm/tui/render_session.py"]
    manifest = {"head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(), "sources": {}}
    for name in sources:
        baseline = OUT / "baseline" / name
        old_head = subprocess.check_output(["git", "show", f"HEAD:{name}"], cwd=ROOT).decode("utf-8")
        old = baseline.read_text(encoding="utf-8")
        assert old_head.replace("\r\n", "\n") == old.replace("\r\n", "\n"), name
        manifest["sources"][name] = {"baseline_sha256": hashlib.sha256(baseline.read_bytes()).hexdigest(),
                                    "after_sha256": hashlib.sha256((ROOT/name).read_bytes()).hexdigest(), "baseline_matches_head": True}
    suites = ET.parse(OUT / "tests.xml").getroot().findall("testsuite")
    tests = {k: sum(int(s.attrib.get(k, 0)) for s in suites) for k in ["tests", "failures", "errors", "skipped"]}
    summary = {"generated_utc": datetime.now(timezone.utc).isoformat(), "live": arms, "navigation": nav,
               "tests": tests, "manifest": manifest}
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    def table(headers, rows):
        return "<table><thead><tr>"+"".join(f"<th>{html.escape(str(v))}</th>" for v in headers)+"</tr></thead><tbody>"+"".join("<tr>"+"".join(f"<td>{html.escape(str(v))}</td>" for v in row)+"</tr>" for row in rows)+"</tbody></table>"
    labels = {"before": "原版字符读取", "clarified": "仅澄清字符偏移说明", "after": "新增按行读取 + 清晰说明"}
    live_table = table(["工具版本", "6轮内答对", "工具调用合计", "模型轮数", "任务耗时合计"],
        [[labels[a], f"{arms[a]['completed_correctly']}/4", arms[a]["tool_calls"], arms[a]["model_rounds"], f"{arms[a]['task_seconds_sum']:.1f}s"] for a in labels])
    task_table = table(["真实代码任务", "原版", "只澄清说明", "按行读取"],
        [[task]+["正确完成" if next(r for r in live if r['task']==task and r['arm']==a)['correct'] else "耗尽6轮，未完成" for a in labels]
         for task in ["autosave_failure", "broken_latest", "compaction_boundary", "edit_once_scope"]])
    usage_table = table(["版本", "input_tokens", "cache_read_input_tokens", "output_tokens", "工具返回字符"],
        [[labels[a], arms[a]["usage"]["input_tokens"], arms[a]["usage"]["cache_read_input_tokens"], arms[a]["usage"]["output_tokens"], arms[a]["returned_chars"]] for a in labels])
    ui_rows = []
    for n in [500, 2000, 10000]:
        old, new = [next(r for r in data["ui"]["results"] if r["entries"]==n and r["arm"]==a) for a in ["before", "after"]]
        ui_rows.append([n, f"{old['warm_frame']['p50_ms']:.2f} ms", f"{new['warm_frame']['p50_ms']:.2f} ms", f"{old['warm_frame']['p50_ms']/new['warm_frame']['p50_ms']:.1f}×", f"{old['cold_frame_ms']:.1f} → {new['cold_frame_ms']:.1f} ms"])
    ui_table = table(["历史条数", "修改前热刷新中位数", "修改后", "加速比", "首次构建（单次）"], ui_rows)
    nav_table = table(["确定性读取方式", "调用合计", "返回字符合计"], [
        ["原版：默认8000字符逐页定位", nav['before_calls'], nav['before_output_chars']],
        ["原版：改用20000字符最大页", nav['max_page_calls'], nav['max_page_output_chars']],
        ["新版：直接读取目标行范围", nav['after_calls'], nav['after_output_chars']]])
    document = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>CortexTerm 功能优化与对照实测</title><style>
body{{margin:0;background:#f3f5f7;color:#16222c;font:16px/1.8 'Microsoft YaHei',sans-serif}}main{{max-width:1080px;margin:40px auto;padding:40px 48px;background:white;border:1px solid #dce2e8;border-radius:12px}}h1{{font-size:30px;margin:0}}h2{{font-size:22px;margin-top:38px;border-bottom:1px solid #ddd;padding-bottom:8px}}p{{margin:12px 0}}.meta{{color:#64717d;font-size:14px}}table{{border-collapse:collapse;width:100%;font-size:14px;margin:20px 0}}th,td{{border:1px solid #dce2e8;padding:10px 12px;text-align:left}}th{{background:#edf2f6}}.lead{{padding:18px 22px;background:#edf5ff;border-left:4px solid #2865a8}}code,pre{{font:13px/1.7 Consolas,monospace}}pre{{background:#f4f5f7;padding:16px;white-space:pre-wrap}}a{{color:#205fa1}}@media(max-width:700px){{main{{padding:20px;margin:8px}}table{{font-size:12px}}th,td{{padding:6px}}}}@media print{{body{{background:white}}main{{border:0;margin:0;padding:0}}h2{{break-after:avoid}}tr{{break-inside:avoid}}}}
</style><main><h1>CortexTerm：功能优化与对照实测</h1><p class="meta">2026-10-17 · 本地源码修改，未提交 / 推送 GitHub · 基线 {manifest['head'][:12]}</p>
<div class="lead">落地三项改动：按行读取代码、长历史界面刷新优化、Content-Length 分片接收修复。对照使用修改前的实际源码；原始测量与调用记录全部保留。</div>
<h2>1. 搜索能定位行号，读取也应能直接用行号</h2>
<p>原版 grep_files 返回“文件:行号”，read_file 却只支持字符偏移，且工具说明未写清坐标单位。实测模型把第 427 行传成 offset=420，反复读到文件开头。</p>
<p>新增 start_line / end_line，使用从 1 开始的闭区间，并在输出中标注行号。保留原字符接口；两种坐标混用直接报错。单次最多 200 行、20000 个源字符，截断时返回准确的继续读取位置。grep_files 同时修复单文件路径搜索。</p>
<p>使用已有模型 <b>{html.escape(live[0]['model'])}</b>，固定四个真实代码行为诊断任务。每题最多 6 轮模型调用、24 次工具调用、每次输出上限 4096 tokens；只有 grep_files/read_file，三组共享相同的 grep 实现、题目、代码快照和系统提示。原版 / 新版使用交替 AB / BA 顺序；澄清说明组随后单独补测。</p>
{live_table}{task_table}
<p><b>结论：</b>只澄清说明已修复大部分问题；新增行范围读取又减少了定位调用。在此次四题试测中，相比澄清说明组，调用从 23 降到 13，任务耗时合计从 107.3s 降到 72.4s。这里只能证明这几个代码定位任务的改善；每组每题仅运行一次，不能作为通用成功率、SWE-bench 得分或稳定延迟结论。</p>
<p>原版的 0/4 表示在统一预算内没有完成，并非四题最终都回答错误。一次原版调用在最后一轮读到了完整文件，若继续给预算可能答对。新版也有一题选择了字符分页，所以不能将所有收益归于行范围接口。</p>
<details><summary>API 原始用量与调用日志</summary>{usage_table}<p>保留供应商原字段，不换算费用；缓存命中会受调用顺序影响。新版工具返回字符总量高于失败的原版，不声称相对原版节省所有工具输出。耗时合计为单任务墙钟时间相加，两任务并发执行，不代表整个实验实际历时。</p>
<p><a href="navigation-live.json">原版 / 新版逐次工具输入、输出、usage</a> · <a href="navigation-clarified.json">仅澄清说明对照</a> · <a href="navigation-tasks.json">题目和独立答案</a></p></details>
<h2>2. 82 个真实函数的定位开销</h2>
<p>纳入 12 个生产文件中的全部 82 个匹配函数：文件不少于 12000 字符、函数 5–80 行且起点位于第 8000 字符之后。已知目标行范围，对比字符分页与直接按行读取，逐行检查新版返回内容完整。</p>
{nav_table}
<p>这是一组明确筛选的文件后半段定位任务，不代表所有代码读取。默认分页的调用从 185 降到 82；如果旧版改用最大页，调用已能降到 88，新版主要收益变为少返回无关内容。这里统计字符，不冒充 token 或实际 API 节费；不包含 shell / sed 等替代工具。文件仍按原方式读入内存，没有宣称磁盘 I/O 减少。</p>
<h2>3. 长历史刷新：保留高度，按可见范围渲染</h2>
<p>旧缓存最多约 500 条，但每次刷新会多次扫描整段历史并渲染每条内容；历史超过缓存容量后反复淘汰。改为保留活动历史的布局高度与累计位置，校验内容变化后用二分定位窗口，只生成可见项的渲染文本。兼容每帧重新复制列表、折叠、内容更新和宽度改变，并统一滚动与渲染的宽度。</p>
{ui_table}
<p>调用真实 render_screen，包含列表快照和鼠标区域计算；输出写入内存，<b>不包含终端绘制</b>。100列 / 30行内容区，合成中文、英文与工具消息，各规模热刷新测 8 次。两版普通画面和滚动画面文本一致。2000 条历史的每次热刷新，消息重渲染从 8000 次降到 0；滚到新区域仍按需渲染。</p>
<p>渲染文本缓存保持约 500 条；布局元数据随当前历史线性增长。每帧仍需 O(N) 校验状态，不能声称整体 O(可见条数)。首次打开和终端改宽仍要重新计算布局。</p>
<h2>4. 分片 MCP 回复不再被误判为进程退出</h2>
<p>修复 Content-Length 分支将一次 read(n) 当作必定能读满的问题。现在累积读取至完整帧；真实 EOF 仍唤醒等待请求并返回错误。</p>
<p>真实子进程先发送 5 个 body 字节，间隔 30ms 再发送剩余 UTF-8 数据。Content-Length 修改前 0/3 成功（服务进程仍活着，却报退出），修改后 3/3 成功且可继续调用；newline-json 两版均 3/3 成功。另有多帧、单字节切分、半帧 EOF 回归测试。</p>
<h2>验证、复现与边界</h2>
<p>完整测试：<b>{tests['tests']-tests['skipped']-tests['failures']-tests['errors']} 通过、{tests['skipped']} 跳过、{tests['failures']+tests['errors']} 失败</b>。新增覆盖行范围、字符兼容、截断续读、路径边界、长历史缓存、视口等价、鼠标命中、滚动宽度、MCP 短读与 EOF。<a href="tests.xml">测试结果</a></p>
<pre>cd D:\\MiniCode\\CortexTerm
C:\\Python314\\python.exe benchmarks/optimization_evidence.py
# 下两条会使用现有模型接口额度；不会改代码或用户会话
C:\\Python314\\python.exe benchmarks/navigation_ab.py
C:\\Python314\\python.exe benchmarks/navigation_ab.py --clarified-only
# 仅生成报告，不调用模型
C:\\Python314\\python.exe benchmarks/write_optimization_report.py</pre>
<p><a href="measurements.json">离线原始样本</a> · <a href="summary.json">聚合数据与修改前后 SHA-256</a>。测试使用隔离用户目录；模型实验只开放读取代码快照的工具，未读取私人会话，不保存密钥。</p>
<p><b>可用于项目表述：</b>围绕代码定位效率与长会话交互进行优化，统一搜索行号与文件读取接口，并通过真实模型调用记录定位坐标误用；实现布局缓存与可见区渲染，在 2000 条合成历史的界面构建测试中将热刷新中位耗时从 624ms 降至 4.1ms；修复 MCP 分片读取导致的误断连。</p>
</main></html>"""
    (OUT / "REPORT.html").write_text(document, encoding="utf-8")
    print(str(OUT / "REPORT.html"))
    print(json.dumps(summary["tests"]))


if __name__ == "__main__":
    main()
