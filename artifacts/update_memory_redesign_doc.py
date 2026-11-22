"""Update the existing offline guide in place, preserving its layout and historical evaluation."""
from pathlib import Path

path = Path(__file__).resolve().parents[1] / "docs" / "memory-v2-design.html"
text = path.read_text(encoding="utf-8")

def replace(old, new):
    global text
    if text.count(old) != 1:
        raise RuntimeError(f"Expected one occurrence: {old[:100]}")
    text = text.replace(old, new)

replace("IMPLEMENTATION GUIDE · 2026-10-20", "IMPLEMENTATION GUIDE · 2026-10-21")
replace("代码基线 42657d1", "单次 BM25 · 候选先提取")
replace("<tr><td><code>graph</code></td><td>hybrid 搜索时，是否尝试扩展共享实体的一跳关联记忆。</td><td>false</td></tr>",
        "<tr><td><code>graph</code></td><td>旧设置兼容保留，但已停用排名扩展。</td><td>不参与搜索</td></tr>")
replace("独立请求提取 API", "提取，再按需比较")
replace("<li><strong>找可比较的旧经验。</strong><p>用本轮用户问题对可见旧经验的正文做 BM25，取前 8 个，再只向提取模型提供 local 范围的记录。提供旧 ID、正文和版本，用于判断是否重复或被明确修正。这里没有穷举全部旧记忆。</p></li>",
        "<li><strong>先提取候选。</strong><p>第一次模型调用只看这一轮材料，返回零到四条候选。程序核验原消息 ID 和准确引文，把已校验候选持久化到 turn_candidates；空候选直接完成。</p></li>")
replace("<li><strong>单独调用当前配置的模型。</strong><p>使用当前 runtime 的模型和接口配置，经 AnthropicModelAdapter 发请求，不另外指定一个“更小模型”。请求里没有工具；输出预算 2,400 tokens、配置的请求超时 45 秒。不会让提取模型继续执行编码工具。</p></li>",
        "<li><strong>再用候选找旧经验。</strong><p>用候选的正文、关键词、实体查找旧记录。先分可替代 local 自动经验和只读参考两组，再分别选前八条；同轮最多四条候选，各自有比较名单。只读参考可以来自 user/project/local，但不能被自动覆盖。</p></li>")
replace("<li><strong>让模型提出候选，程序验证后发布。</strong><p>模型最多提出 4 条；没有可复用信息时返回空列表。程序检查结构、出处和更新目标，再用事务写入经验与任务状态。</p></li>",
        "<li><strong>必要时第二次调用模型比较。</strong><p>精确重复直接去重，没有旧命中直接新增；否则同轮候选批量比较，返回 ADD、NOOP 或 SUPERSEDE。程序限制替代目标和版本，并用事务提交。使用当前 runtime 的模型，无工具；提取输出预算 2,400 tokens、比较 1,600 tokens，请求超时配置 45 秒。</p></li>")
replace("<tr><td>supersedes</td><td>指明本条经验修正了哪些旧记录。</td><td>只能指向本次提供的旧记录，并检查来源类型、版本、作用域。</td></tr>",
        "<tr><td>supersedes</td><td>第一阶段保持空数组，不直接选旧 ID。</td><td>第二阶段用 decisions 的 SUPERSEDE + targets 表达替代；只能修改比较名单中的 local 自动经验。</td></tr>")
replace("运行时默认每进程最多 30 次提取调用；失败尝试也占用额度。用尽后不领取新任务，pending 留待以后处理。", "运行时默认每进程最多 30 次记忆模型调用，由提取和比较共用；失败尝试也占额度。一轮正常处理一次提取、必要时一次比较。两阶段之间用尽预算则保存候选、放回 pending，不消耗失败次数；恢复时继续比较，不重新提取。")
replace("model.py::extract / complete", "model.py::extract / consolidate / complete")
replace("只比较本次检索出的旧记录；改写措辞可能漏掉。不会把新出处自动追加到旧经验。", "精确去重检查可见有效旧记录及同批候选；改写措辞再由比较模型判断。不会把新出处自动追加到旧经验。")
replace("自动提取不能替换它。显式 remember 可指定旧 ID 修正。", "自动流程只参考它；local 导入经验及 project/user 记录同样只读。显式 remember 可指定同 scope 旧 ID 修正。")
replace("<code>service.py::_validate_proposal / remember</code>", "<code>service.py::_comparison_context / _validate_decisions / remember</code>")

start = text.index("<h3>第三步：raw 和 hybrid")
end = text.index("</section>", start)
text = text[:start] + '''<h3>第三步：所有候选一起排一次，原文重叠命中合并</h3>
<p><strong>raw：</strong>历史片段与显式/导入经验；<strong>hybrid：</strong>再加入自动提取经验。每条经验构造一个“正文 + 关键词 + 实体”文本，每个原文片段构造一个文本，统一计算一次 BM25。取消 RRF，没有经验的第二次投票，也没有时间排名加分。</p>
<figure class="diagram">
<svg viewBox="0 0 980 410" role="img" aria-labelledby="search-title search-desc">
<title id="search-title">按话题搜索与按时间浏览分开处理</title>
<desc id="search-desc">非空 query 先按作用域状态和可选时间筛选，再将经验和原文片段统一 BM25 排名。空 query 必须有时间范围，仅浏览原始 turn 的时间和用户问题，按时间分页。</desc>
<rect class="node" x="260" y="15" width="460" height="55" rx="10"/><text class="strong" x="490" y="48" text-anchor="middle">memory_search(query, 时间范围, cursor)</text>
<path class="edge" d="M490 70 V95 H245 V120"/><path class="edge" d="M490 95 H735 V120"/>
<rect class="node accent" x="25" y="122" width="440" height="75" rx="10"/><text class="strong" x="245" y="151" text-anchor="middle">query 非空：话题搜索</text><text class="sub" x="245" y="178" text-anchor="middle">先筛作用域、有效状态及可选时间</text>
<rect class="node" x="515" y="122" width="440" height="75" rx="10"/><text class="strong" x="735" y="151" text-anchor="middle">query 为空：历史浏览</text><text class="sub" x="735" y="178" text-anchor="middle">必须提供时间范围；只取 turns</text>
<path class="edge" d="M245 197 V224"/><path class="edge" d="M735 197 V224"/>
<rect class="node accent" x="25" y="226" width="440" height="75" rx="10"/><text class="strong" x="245" y="255" text-anchor="middle">经验＋原文片段 → 一次 BM25</text><text class="sub" x="245" y="282" text-anchor="middle">重叠命中合并，得分不相加</text>
<rect class="node" x="515" y="226" width="440" height="75" rx="10"/><text class="strong" x="735" y="255" text-anchor="middle">按 recorded_at、id 从早到晚</text><text class="sub" x="735" y="282" text-anchor="middle">用户问题预览＋时间＋整轮 ID</text>
<path class="edge" d="M245 301 V328"/><path class="edge" d="M735 301 V328"/>
<rect class="node model" x="25" y="330" width="440" height="58" rx="10"/><text class="strong" x="245" y="364" text-anchor="middle">匹配摘录、BM25 分、出处</text>
<rect class="node model" x="515" y="330" width="440" height="58" rx="10"/><text class="strong" x="735" y="364" text-anchor="middle">历史页＋next_cursor；score 为 null</text>
</svg>
<figcaption class="caption">图 3 · 时间不参与话题打分。纯时间浏览不混入经验；有更多历史时用原范围和游标继续。</figcaption>
</figure>
<p>同一条消息的相邻片段，如果命中了同一个原文位置，合并成一个结果并保留最高 BM25 分。不同位置的事实不会因为同属一轮就被删掉。经验和其来源原文仍是不同结果，类型和出处明确标注，不声称完成语义去重。</p>
<p>话题结果的 <code>score</code> 就是 BM25 分数，不是概率或真实性评分；不同查询、不同候选库的分数不应直接比较。关键词别名只增加词项匹配机会，不保证任意语义问法都能搜到。</p>
<details><summary>时间浏览示例与公式</summary>
<p>“昨晚聊了什么”：query 为空，按时间列每轮用户问题；看某轮实际结果再 memory_read(turn_id)。“昨晚测试为什么失败”：query 填测试相关词，先限昨晚，再 BM25，字体记录不会因时间符合而被加进结果。</p>
<p>BM25 对每个查询词累计：<code>IDF × tf × 2.2 / (tf + 1.2 × (0.25 + 0.75 × 文档长度 / 平均长度))</code>；<code>IDF = ln(1 + (N - df + 0.5) / (df + 0.5))</code>。tf 是词频，df 是包含该词的候选数量。</p>
<p>旧 graph/embedder 参数不再参与检索；旧关系和向量表保留，不删除用户数据。正常搜索无额外模型请求。</p>
</details>
<p class="source">源码：<code>service.py::search / _browse_history / _collapse_overlaps</code>；<code>store.py::history_page</code>；<code>retrieval.py::tokenize / bm25 / excerpt / parse_time_range</code>。</p>
''' + text[end:]

replace("每条返回 ID、类别、时间、来源、融合分数、出处 ID；statement 最长 1,200 字符。还返回搜索 trace。", "话题返回类型、范围、时间、BM25 分、命中词、出处和约 1,200 字符的命中摘录。纯时间返回用户问题预览、整轮 ID、next_cursor，分数为 null。")
replace("只查时间时 query 可省；limit 默认 5，最大 10。", "只查时间时 query 可省；后续页传 cursor 和相同时间范围。limit 默认 5，最大 10。")
replace("搜索到原文片段后，拿片段 ID 调用 read，当前实现会打开<strong>整个来源 turn</strong>；拿事件 ID 可以打开单个原始事件。", "拿片段 ID 调用 read，读取<strong>该片段</strong>；拿 source_ids 的事件 ID 读取完整原始消息；拿 source_turn_ids 的 turn ID 读取整轮。")
replace("<tr><td>vectors</td><td>经验 ID、模型 ID、向量 JSON。</td><td>给可注入 embedder 预留；当前正常配置不用。</td></tr>", "<tr><td>vectors</td><td>兼容保留的旧向量数据。</td><td>当前检索不读取或生成向量。</td></tr>\n<tr><td>turn_candidates</td><td>已校验的提取候选 JSON。</td><td>第二阶段失败或预算耗尽时，恢复比较而非重新提取。</td></tr>")
replace("追踪纠正关系；支持实验性一跳关联。", "追踪纠正关系；兼容保留的 related 关系不参与排名。")
replace("<h3>为什么需要租期和 attempts？</h3>", "<p>两阶段之间额度用尽：保存 turn_candidates，running 回 pending，不消耗失败次数。比较失败则 failed；人工重试时复用候选，重新检索旧经验。依据旧经验作 NOOP 的提交也检查旧记录版本，防止比较期间它已失效却丢掉新候选。</p>\n<h3>为什么需要租期和 attempts？</h3>")
replace("带关键词时先按时间过滤，再做排名；时间通道也可返回没有共享关键词的原始对话或显式记忆。", "带关键词时先按时间过滤，再做一次 BM25；空查询仅按时间分页列原始对话，不混入经验，也不计算相关性分。")
replace("搜索结果，以及各通道 ID、时间窗口、候选数、耗时。", "搜索结果、BM25 或 chronological 策略、时间范围、候选数或翻页游标、耗时。")
replace("默认无 embedder 时不调用模型", "不调用模型")
replace("主模型填写时间范围，工具校验 ISO 8601 参数；BM25/RRF 在时间与作用域范围内检索。", "话题统一 BM25；时间仅作过滤。空查询按时间分页浏览历史。")
replace("<tr><td>向量语义检索</td><td><span class=\"pill off\">仅预留接口</span></td><td>正常配置没有 embedder，没有实测收益。</td></tr>", "<tr><td>向量语义检索</td><td><span class=\"pill off\">未启用</span></td><td>现采用单次 BM25，不调用 embedder。</td></tr>")
replace("<tr><td>关联扩展</td><td><span class=\"pill optional\">实验开关</span></td><td>共享实体的一跳候选扩展；默认关闭。</td></tr>", "<tr><td>关联扩展</td><td><span class=\"pill off\">已停用</span></td><td>保留关系用于查看，不参与搜索排名。</td></tr>")
replace("<tr><td>BM25、中文拆词、RRF</td><td><a href=\"../cortexterm/memory_v2/retrieval.py\">memory_v2/retrieval.py</a> · tokenize / bm25 / rrf</td>", "<tr><td>BM25、中文拆词、摘录</td><td><a href=\"../cortexterm/memory_v2/retrieval.py\">memory_v2/retrieval.py</a> · tokenize / bm25 / excerpt</td>")
replace("service.py · search 中的 time 通道", "service.py · _browse_history；store.py · history_page")
replace("该 BM25 通道零命中；日期通道可直接按记录时间加入原始 turn。", "话题搜索零命中就返回空。空 query 的日期浏览直接按时间分页列原始 turn，不做相关性排名。")
replace("搜索时使用原文、经验正文和关键词实体三路排名。", "搜索时将经验正文加关键词实体与原文片段放在一起，计算一次 BM25。")
replace("保留可追溯历史和按需记忆工具，自动提取、预注入和关联扩展分别设开关。", "保留可追溯历史和按需记忆工具，自动提取和预注入分别设开关；关联扩展现已停用。以上成绩属于旧版实现，不能代表本次单次 BM25 与两阶段更新的效果。")
path.write_text(text, encoding="utf-8")
print("Updated", path)
