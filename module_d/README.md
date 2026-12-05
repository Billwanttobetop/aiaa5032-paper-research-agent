# D · 调度、引用与补检

**负责人 Guo Xuan。** 正式入口调用 [adapter.py](adapter.py) 的 `build_controller(store, search, compare)`。三个参数依次是 A 的论文存储、B 的检索器和 C 的比较函数。把自己的调度器从这里返回即可。使用团队传入的对象，合并新的 A、B 或 C 后会自动接入。

## 在十篇论文的语料上运行

以下代码从项目根目录运行，使用完整的 A → B → C → D 流程。CoOp 表 1 的两个数都能定位到第 8 页，但它们的原始行标为待复核，比较所需的条件也不齐。预期 C 返回 `unknown`、`difference == None`，并给出需要补查的字段。

```python
import json
from pathlib import Path
from paper_agent.runtime import build_agent

corpus = json.loads(Path("examples/full10.json").read_text(encoding="utf-8"))
agent = build_agent(corpus)
pid = "arxiv_2109_01134"
table = pid + "::tab_000::T1::"
question = {
    "text": "CoOp 表 1 中 58.18 和 55.87 是否能直接比较？",
    "kind": "result",
    "pairs": [[table + "res_0000", table + "res_0005"]],
}
run = agent.answer_question(question, [pid])
pair = run["comparison"]["result_table"][0]
print(pair["label"], pair["difference"], run["follow_up_questions"])
print([step["tool"] for step in run["trace"]])
```

## 在自己的控制器中连接 A、B、C

| 步骤 | 调用与处理 |
|---|---|
| 选论文 | `bundle = store.get_paper(pid)`。依照用户给定的论文顺序收集卡片，保留 `paper_id` 和 `source_version` |
| 查原文 | `hits = search.search_evidence(text, paper_ids, top_k=5)`。保存 `hits.strategy` 和已返回证据 ID。单篇 `kind="lookup"` 可以直接返回有页码的摘录；`unranked` 摘录要标注相关性仍待确认 |
| 查图 | `figure = store.get_figure("arxiv_2109_01134::fig_000")`。团队接口使用一个图 ID，可从 `figure["caption"]` 读图注，从 `figure["image_assets"]` 找裁图；若使用生成的描述，应标明其来源。Figure 1 的独立图注证据 ID 为 `arxiv_2109_01134::fig_000::ev_caption` |
| 比较方法 | 向 `compare(question, cards, evidence, rows)` 传回从 A 取得的卡片与 B 选中的原证据。用 `kind="method"` 和 `fields=["method"]` 指定比较维度，使用 C 每个方法单元格的引文回答 |
| 比较数值 | 显式 `pairs` 的第一项是参考行，第二项是候选行。在所选论文的 `bundle.rows` 中按这两个 `row_id` 取行，传给 C。使用整表数据的问题先按 B 命中的数值证据缩小范围；候选太多或缺少第二行时，可请用户指定行对 |
| 返回结果 | 保留 `status, mode, question, paper_ids, answer, sources, follow_up_questions, trace, comparison`。读者可以从答案找到证据 ID 和 PDF 页码，再用同一版本的 A 取回原文 |

**后续接入自适应补检时**，可把上述 CoOp 问题作为联调案例。对 `unknown`，从 `follow_up_questions` 选择一个待查条件，继续在同一论文版本中检索，用证据 ID 去重，把新证据连同原来的问题和行对送回 C。若没有取得新证据或预算耗尽，保留 `partial` 和待查原因。原始行仍带冲突或待审核标记时，保留它的状态。对 `mismatched`，使用 C 已定位的差异回答，例如 ProGrad 的 Base 和 New 分组不同。每轮用 `paper_agent.tracing.trace_step` 记录调用，失败时从 `PipelineError.trace` 查看最后成功和最先失败的环节。起步版 D 执行一次检索并返回待查项，自适应循环留给本模块实现。

## 验收

```sh
python3 -B -m unittest module_d.test_contract tests.test_full10_integration tests.test_team_workflow -v
```

`PublicControllerContractTests` 测新的公开工厂，`FixedControllerRegressionTests` 单独测交付时的固定策略。换成新控制器后，还应运行一条单篇图注问题和一条跨论文方法问题，检验前者给出图注页码、后者返回 C 的带引文比较。完整命令和期望见[团队交接指南](../CONTRIBUTING.md)。

## 自适应控制器（已实现）

`module_d/adaptive.py` 提供 `AdaptiveController`；正式入口 `module_d.build_controller`
已指向它，`module_d/adapter.py` 的 `FixedController` 保留为对照与回归。

| 规则 | 值 | 说明 |
|---|---|---|
| 最多比较轮数 | 2 | C 返回 partial / unknown 时补检后重跑一轮 |
| 最多检索次数 | 3 | 含首轮；用完即停，不空转 |
| 停止原因 | `done` / `no_progress` / `budget` / `no_follow_up` / `max_rounds` | 写在返回值的 `stop_reason` |
| 补检顺序 | 先查缺证据的论文，再取 `follow_up_questions[0]` | 单篇补检会改变 B 的输入集合，才可能拿到新证据 |
| 引用核验 | claim 的 `evidence_ids` 必须都在 `sources` 里 | 不在则记为 issue 并标 `partial` |

返回结构在原有九项之外增加 `budget`（`searches` / `rounds`）与 `stop_reason`，
其余键不变，`trace` 里每一轮检索和比较都有记录。

```sh
python3 -B -m unittest module_d.test_adaptive_contract -v   # 公开契约
python3 -B -m module_d.compare_fixed_vs_adaptive            # 固定 vs 自适应
```

在"两步检索"的 B 上（第一次空手、第二次给证据）：固定流程 1 次检索后返回
`unknown` 和 15 条待查；自适应在第 2 次检索拿到证据后变成 `mismatched`、0 条待查。
在仓库自带的四个案例上，自适应与固定流程结果一致，只是多记了 `stop_reason`。
