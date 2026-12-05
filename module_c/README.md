# C · 论文比较与数值核验

负责人 Jialong Du。D 调用 C 来比较方法、核对实验条件并计算差值。以下命令均在项目根目录执行。

## 使用队友的 Full10 数据

从项目根目录运行 `python3 -B -m paper_agent ask --case base-new`。D 用团队入口注入的 `compare` 调用 C，`comparison.input_scope` 列出可用行数和真正送入比较器的行 ID。显式指定的行对即使缺证据也保留在输出里，便于 D 继续检索。SDK 中待复核、歧义或冲突的值保留原始记录和状态，由 C 返回未解决字段。其他输入与单独运行 C 的方法如下。[A 字段映射](../module_a/README.md) · [Full10 验收](../tests/test_full10_integration.py)

## 把 Module C 接到自己的数据

```python
import json
from pathlib import Path
from module_c import compare_papers

group = next(g for g in json.loads(Path("results/paper_inputs.json").read_text())["groups"]
             if g["id"] == "ece")
answer = compare_papers(group["question"], group["cards"], group["evidence"], group["rows"])
print(answer["result_table"][0]["difference"]["absolute"])  # -3.77
```

也可运行 `python3 -m paper_agent compare input.json`。文件顶层包含 `question`、`cards`、`evidence` 和 `rows` 四项。可以从 [已保存的四个研究输入](../results/paper_inputs.json) 中任取一个题组作为完整示例。评测参考答案只供评分器使用。

可以保留论文记录，换成自己的问题。下面的命令直接指定“未校准”为参考行、“温度缩放”为候选行。多次传入 `--pair` 可以在同一问题中指定多个行对。

```sh
python3 -m paper_agent compare examples/papers.json \
  --question '温度缩放让 CIFAR-10 上的校准误差降低了多少？' \
  --kind result --pair uncalibrated temperature
```

| 参数 | 格式和含义 |
|---|---|
| `question` | 普通中英文问题，或含 `text` 和 `kind` 的对象。可指定 `fields`、`required_settings` 和有序的 `pairs`。每对先写参考行，再写待比较行 |
| `cards` | 选定论文列表，每项有 `paper_id, source_version, fields`。方法字段含 `value, evidence_ids`。摘要可附原文 `quote`，多个来源可用 `quotes` 按证据 ID 逐条定位 |
| `evidence` | 每段包含唯一的 `evidence_id, paper_id, source_version, page, type`。页码从 PDF 文件第一页算起。`text` 保存证据，图可用 `caption` 或 `description` 并保留文字来源。表格可用 `cells` 把每个 `row_id` 绑定到精确单元格 |
| `rows` | 每项含 `row_id, paper_id, source_version, method, value, unit, direction, settings, evidence_ids`。设置与数值可写成 `{"status":"conflict","value":null,"evidence_ids":[...]}`，让 C 保留上游不确定性 |
| 输出 | `method_table`、`result_table`、`claims`、`issues`、`follow_up_questions`、来源与调用用量。结论返回原证据 ID、带页码的引用和文本块 ID |

没有显式指定行对时，C 可按问题中出现的指标、数据集和预测长度缩小范围。它按输入行顺序建立参考关系。对于指定基线的研究评测，用 `pairs` 固定比较方向。

### 判定与计算

1. 方法比较逐论文、逐字段生成表格。C 检查引用属于哪篇论文和哪个版本，并定位引句。调用模型时，可以按问题选择维度，或从现有段落提取卡片缺失的字段。上游明确标记的冲突会保留给 D。
2. C 核对数据集、版本、划分、任务、指标名称、指标定义、聚合方式、单位及方向。每行 `settings` 中的额外键也参与核对。预测任务额外检查预测长度与输入特征。队友应在 A 的记录中统一这些字段的命名和标识。
3. 只要有已证实的差异，该对即为 `mismatched`。没有已知差异但缺少必要记录时为 `unknown`，并列出该查哪一行的哪项信息。其余为 `matched`。各行对独立判定。
4. 对匹配的行，先换统一单位，再用十进制计算“候选值减参考值”和“差值除以参考值绝对值，再乘 100”。参考值为零时只给绝对差。支持分数、计数、比例与百分比，以及秒、毫秒和微秒。对“0.50 ± 0.02”这样的数据，保留原始写法，用 0.50 计算点估计差值。
5. C 优先核对绑定的表格单元格。仅有文本时，检查被引内容中是否出现该数值。模型根据已检查的事实选择受约束的表述。输出中的数值、文字或引用与允许的事实不一致时，C 记录问题并返回已核验的表述。对原文含义和表头归属的判断仍可在评测复核表中逐条检查。

### 模型与费用

默认运行使用本地记录和 Python 规则，API 调用数为零。需要模型时，设置下表中的变量并在 CLI 加 `--model`，或传入 `model=ModelClient.from_env()`。接口使用兼容 Chat Completions 的 JSON 响应。

| 变量 | 用途 |
|---|---|
| `AIAA_MODEL_BASE_URL`、`AIAA_MODEL_NAME`、`AIAA_MODEL_API_KEY` | 学校实际发放的服务地址、模型 ID 和凭据。提案计划使用校园 DeepSeek-V4-Flash |
| `AIAA_MODEL_TEMPERATURE`、`AIAA_MODEL_MAX_TOKENS`、`AIAA_MODEL_TIMEOUT` | 固定生成参数与请求超时，便于复跑 |
| `AIAA_MODEL_INPUT_RMB_PER_MTOK`、`AIAA_MODEL_OUTPUT_RMB_PER_MTOK` | 每百万输入、输出 token 的人民币价格。按实际服务费率填写 |
| `AIAA_BUDGET_LEDGER` | 可选的共享 SQLite 文件。启用后，每次付费请求先原子预留费用，再按返回用量结算。超时且账单不明时保留该笔预留 |
| `AIAA_BUDGET_MEMBER`、`AIAA_BUDGET_MEMBER_RMB`、`AIAA_BUDGET_TEAM_RMB` | 账本中的成员标识、个人上限和全组上限，默认 C、150 元和 600 元。合计范围是使用同一账本的调用端 |

[评测说明](../evaluation/README.md) 包含直接模型、完整方法、移除可比性检查、移除算术检查四种配置，记录成功、失败、用量和每题得分。正式比较按提案使用 30 个比较题组、4 种配置，每题重复 5 次。

## 复现真实论文小试

```sh
python3 -m examples.pilot_manifest
python3 -m evaluation.study run results/paper_inputs.json /tmp/aiaa-paper-run --pilot --offline
python3 -m evaluation.study score results/paper_inputs.json /tmp/aiaa-paper-run
```

首次运行使用新目录。同一批次中断后可用 `--resume` 接续。源代码还提供 [本机 HTTP 协议测试](../tests/http_loopback.py)，可用 `python3 -B tests/http_loopback.py` 检查模型请求、返回格式、失败和用量处理。

### 本次结果与错误分析

- 两篇真实论文的 4 个开发问题均运行成功。3 个带可比性标签的行对均判对，唯一可比行对的绝对和相对差值均通过指定精度检查。方法比较返回两篇论文各自的引句。语义正确性和证据支持率在评分文件中保留为待人工复核。[逐题结果](../results/paper_pilot/scores.json)
- 20 个构造诊断全部通过。缺失证据、划分冲突和量纲不一致都会阻止不可靠的排名。回归测试额外覆盖误抄数值、同一表格读错列、同一题中某一行对缺证据以及模型改写时写错数字。[诊断输出](../evaluation/diagnostic_results.json) · [比较器回归](../tests/test_comparison.py)
- 文本中恰好出现同一个数字时，单靠数字出现无法区分相邻表格列。A 提供按行绑定的 `cells` 后，C 会优先核对指定单元格。模型或上游卡片对原文作出的语义概括，仍需对照其引文复核。扩大论文集后的表现由正式评测衡量。
