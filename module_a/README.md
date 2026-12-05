# A · 论文记录与证据

**负责人 Yehang Zhang。** Full10 v1 是十篇视觉语言提示学习论文的已抽取语料。程序启动时直接读取团队随仓库交付的记录、表格和图像裁图。在项目根目录运行下面的例子，只需 Python 3.10 或更高版本。

## 使用项目接口

```python
from module_a import build_store

store = build_store({"provider": "module_a_full10"})
paper = store.get_paper("arxiv_2109_01134")  # CoOp
print(paper.card["source_version"], len(paper.rows))

row_id = "arxiv_2109_01134::tab_000::T1::res_0000"
row = next(r for r in paper.rows if r["row_id"] == row_id)
cell = store.get_evidence("arxiv_2109_01134::tab_000::T1::ev_cell_0000")
assert row["source_version"] == cell["source_version"]
print(row["raw_value"], row["value"]["status"], cell["page"])  # 58.18, unknown, 8

fig = store.get_figure("arxiv_2109_01134::fig_000")
print(fig["page"], fig["caption"])  # PDF 第 2 页，Figure 1 图注
```

| 队友调用 | 返回内容 |
|---|---|
| `get_paper(paper_id)` | `PaperBundle.card` 存论文卡片和版本，`rows` 存结果行，`evidence_ids` 列出该版本可用的证据。B 用这份 ID 列表建索引，D 把卡片和结果行交给 C |
| `get_evidence(evidence_id)` | 带有 `paper_id`、`source_version`、`evidence_id`、类型及一基 PDF 页码的记录。B 检索后按 ID 读回这一条，可以附加排序分数 |
| `get_figure(figure_id)` | 图注、生成的描述和图像裁图信息。D 可以把图注和 PDF 页码呈现给读者，另外用裁图核查图中断言 |

接口使用 `sha256:` 加原 PDF 的哈希作为 `source_version`。SDK 的 `result_id` 对应 C 的 `row_id`。原证据注册表的 `evidence_id`、原图的 `figure_id` 可以直接传给上述接口。跨页文本在适配层拆成可单独引用的页片段，保留原 `chunk_id`。使用 `paper.evidence_ids` 发现实际可取的 ID。源字段、标准字段和方法映射见 [Full10 适配实现](full10.py) 与[共用接口](../paper_agent/contracts.py)。

## 回查队友交付的原件

原 SDK、数据和说明在 [corpus10_full_v1/](corpus10_full_v1/README_FOR_TEAMMATES.md)。适配代码放在这个目录外。接入 B、C、D 时优先使用上面的团队接口。如果需要调查表头、定位框或裁图，直接查看原 SDK 的返回值。

```python
from pathlib import Path
from module_a.corpus10_full_v1.module_a_sdk import EvidenceStore

sdk = EvidenceStore(Path("module_a/corpus10_full_v1"))
pid = "arxiv_2109_01134"
print(sdk.list_paper_ids())
paper = sdk.get_paper(pid)
print(paper["status"], paper["paper"]["document_version"])
figure = sdk.get_figure(pid, pid + "::fig_000")
print(figure["status"], figure["figure"]["image_assets"][0]["resolved_path"])
source = sdk.get_evidence(pid + "::tab_000::T1::ev_cell_0000")["evidence"]
print(source["raw_text"], source["location"]["pdf_page"], source["location"]["bbox"])
```

原 SDK 的 `get_figure` 接受两个 ID，团队接口只接受全局唯一的图 ID。原 SDK 在返回对象里用 `ok`、`partial` 或 `failed` 表示读取状态；团队接口查找不存在的 ID 时抛出 `KeyError`。表内 `field_evidence` 可区分数值、指标、数据集等各自的来源，`raw_value` 保留不确定度和其他原始写法。图中的 `source_regions` 和 `image_assets` 分别给出 PDF 坐标和本地裁图路径。绝对的 `resolved_path` 随机器变化，保存引用时用原相对路径、图 ID 和 PDF 页码。

## 数据范围和核验

| 交付内容 | 数量 |
|---|---:|
| 论文与文本块 | 10 篇、255 个原始块 |
| 正式结果行 | 2,346 行，来自 `results.jsonl` |
| 图与证据 | 74 张图、3,750 条原始注册证据 |

证据注册表、文本块和图是三类原始集合。255 个原始块按页拆为 341 个可引用片段。连同 3,750 个注册对象和 74 张图，团队接口共提供 4,165 个可查 ID；`len(paper.evidence_ids)` 给出其中属于指定论文的记录数。原件中 1,565 条结果标记为 `extracted`、541 条 `needs_review`、185 条 `ambiguous`、55 条 `conflict`。`run_manifest.json` 记录的结构校验错误数为零，`review_log.jsonl` 为空。适配时保留原 `upstream_status`。示例中的 58.18 可以原样展示，但行状态 `needs_review` 使 `row["value"]["status"]` 为 `unknown`，C 会保留待查。实验条件和原文含义仍需依据每条记录的来源及审核状态判断。比较使用 `results.jsonl`，`results_pre_validation.jsonl` 供追查验证前的记录。

## 验收

```sh
python3 -B -m module_a.verify_full10
python3 -B -m unittest tests.test_full10_integration -v
python3 -B -m unittest module_a.test_contract -v
```

完整性命令核对 259 个文件；传入 `--archive <原ZIP的路径>` 还会比对压缩包和每个成员文件。第二条检查本次真实 A 交付与整条调用链。第三条保留旧式 JSON 输入的接口回归，方便接手人继续复现原有示例。B、D 的替换方法和整套复测步骤见[团队交接指南](../CONTRIBUTING.md)。
