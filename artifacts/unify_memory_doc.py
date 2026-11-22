from pathlib import Path

path = Path(__file__).resolve().parents[1] / "docs" / "memory-v2-design.html"
text = path.read_text(encoding="utf-8")

def section_part(start, end, replacement):
    global text
    a = text.index(start)
    b = text.index(end, a)
    text = text[:a] + replacement + text[b:]

section_part('<section id="switches">', '<section id="walkthrough">', '''<section id="switches">
<span class="section-num">02 / DEFAULT BEHAVIOR</span>
<h2>直接启动，一套记忆功能。</h2>
<pre><code>cortexterm</code></pre>
<p>启动后保存每轮公开历史，后台提取可复用经验；模型需要时调用 memory_search / memory_read。话题查询统一 BM25，纯时间查询按时间分页。不需要选择记忆版本，不自动把旧记忆塞进每轮 system prompt。</p>
<p>有模型配置且有预算时，后台会额外调用已配置的 API。提取与比较共用每进程默认 30 次调用预算；用完后保存待处理任务，下次继续。只需要调整费用时设置 memory.maxExtractionCalls；设为 0 暂停额外调用，留档和已有内容搜索仍可用。</p>
<p>旧 JSON 记忆自动幂等导入，原文件保留；旧 mode、autoExtract、autoRecall、graph 字段不再选择运行策略。数据库故障会报告，不静默切换回旧版全量注入。</p>
<p class="source">源码：<code>memory_v2/runtime.py::create_memory_manager</code>。</p>
</section>

''')
section_part('<h3>可选路径：每轮提前把记忆放进 system prompt</h3>', '</section>', '''<h3>固定采用按需工具检索</h3>
<p>主模型决定需要搜索时再调用工具。内部 context() 接口仍供历史实验和测试使用，产品启动不会自动预注入，也不提供预注入版本选择。历史实验没有证明预注入稳定提高修复率；同样不能声称当前默认方案已经取得效果提升。</p>
''')
section_part('<pre><code># 只保存原文', '<div class="table-wrap"><table><thead><tr><th>观察方式', '''<pre><code>cortexterm</code></pre>
<p>无需额外参数。调整后台调用额度时，可在原 settings.json 内合并这一项，不要覆盖整个配置文件：</p>
<pre><code>"memory": { "maxExtractionCalls": 30 }</code></pre>
''')
section_part('const modes={', 'if("IntersectionObserver" in window)', '')
replacements = {
    '02 · 默认行为与四个开关': '02 · 直接启动与调用预算',
    '后台提取与自动预注入均不是默认开启。': '后台提取默认启用并受调用预算限制；内容通过工具按需读取。',
    '假设以 <code>--memory hybrid --memory-extract</code> 启动，自动预注入仍关闭。': '直接运行 <code>cortexterm</code>，后台整理默认启用，内容按需读取。',
    '启动时，只有开启 <code>autoExtract</code> 且具备模型配置，才创建提取模型并启动': '启动时，有模型配置和可用调用预算，就创建提取模型并启动',
    '<strong>raw：</strong>历史片段与显式/导入经验；<strong>hybrid：</strong>再加入自动提取经验。': '历史片段、显式记忆、导入记忆和自动提取经验都参与搜索。',
    '开启自动提取意味着把选中的历史材料额外发给已配置的模型接口。只开 raw 时不会为了提取再发请求；': '默认后台整理会把选中的历史材料额外发给已配置的模型接口，受调用预算约束；',
    'python -m cortexterm.memory_v2 search "Windows pytest" --mode hybrid': 'python -m cortexterm.memory_v2 search "Windows pytest"',
    '诊断 search 的默认模式是 raw，不是自动沿用 TUI 的当前搜索模式；要看 hybrid 请显式带上 <code>--mode hybrid</code>。': '诊断 search 和 TUI 使用同一套搜索规则，无需传模式参数。',
    '可能没开提取、预算已用完或后台还在处理。raw 下这很正常。': '可能没有模型配置、预算已用完或后台还在处理。',
    '自动提取和预注入分别设开关；关联扩展现已停用。': '默认后台提取并按需调用工具；预注入和关联扩展不再作为产品选项。',
    '不打开 autoExtract、只用 raw，能搜到什么？': '后台调用额度用完后，已有内容还能搜到吗？',
    '开启后留档的原文、显式 remember 和旧版导入记录；不会依赖自动提取经验。': '可以；原文、显式记忆、旧版导入和已经生成的经验仍可查询，尚未处理任务留待以后。',
    '模式、记录数量、队列状态、开关和数据库位置。': '记录数量、队列状态、调用数量和数据库位置。',
    '所有开关演示只改变本文展示，不会修改 CortexTerm 配置。': '本文只说明功能，不会修改 CortexTerm 配置。',
}
for old, new in replacements.items():
    if old not in text:
        raise RuntimeError(old)
    text = text.replace(old, new)
path.write_text(text, encoding="utf-8")
print("Updated unified-memory guide")
