# Module C 评测

在项目根目录执行下列命令。研究运行器支持 macOS 和 Linux，只依赖 Python 标准库。

## 20 个构造诊断

```bash
python3 -m evaluation.diagnostics --output /tmp/aiaa-diagnostics.json
python3 -m unittest evaluation.test_study -v
```

诊断调用公开的 `compare_papers` 接口，使用虚构论文和独立指定的期望值。检查有符号差值、零基线、百分比与百分点、时间单位、任务设置、缺失或冲突的证据、已知冲突优先级。失败时返回非零退出码。JSON 保存每题的期望、模块输出和错误原因。

## 固定输入与参考答案

输入是一个 JSON 文件，顶层为 `{"groups":[...]}`。每组包含以下字段。

| 字段 | 内容 |
|---|---|
| `id`, `split`, `task` | 唯一 ID，`dev` 或 `heldout`，以及 `method` 或 `result` |
| `question` | 固定主问法，使用字符串或 Module C 的问题对象 |
| `cards`, `evidence`, `rows` | 给所有条件的同一份 A 记录、B 检索段落和 A 结果行 |
| `gold.items` | 必答项目，每项为 `{id,description,evidence_ids}`。描述写明应答的事实或应报告的未知项，保留原始 PDF 证据清单中的引用 |
| `gold.pairs` | 按基线到候选顺序列出行对及 `matched`、`mismatched`、`unknown` 标签。方法题允许空列表 |

下面是一个参考行对。绝对差值采用输出的标准单位。`places` 为规定显示的小数位，默认 2。绝对差值与相对差值分别评分，按十进制四舍五入后比较，漏答算错。零基线时填 `"relative_percent": null`。

```json
{"baseline":"aster-96","candidate":"birch-96","label":"matched","absolute":"-0.05","relative_percent":"-10","unit":"score","places":2}
```

正式研究每个 split 包含 10 个方法题组、5 个结果题组，每组保留一种主要问法，固定 B 的检索预算为 5 段。实际返回少于 5 段时保留此题，在组对象的 `retrieval_shortfall` 中写明原因。若同时附上 A 的图证据，用 `retrieved_passage_ids` 列出 B 实际返回的 ID，剩余证据可为 `figure`。开发结束后冻结代码和输入，由负责标注的同学对照 PDF 复核保留集。运行器将输入与参考标签分开，只向模块传入 `question`、`cards`、`evidence`、`rows`。它检查重复题组和跨集合重复的同论文主问法。

## 运行与人工复核

`MANIFEST.json` 是上述输入文件，`RUN_DIR` 是新目录。

```bash
# 离线小试，执行一次带规则的 full
python3 -m evaluation.study run MANIFEST.json RUN_DIR --pilot --offline

# 正式研究，先配置 Module C 使用的模型地址、名称与凭据
python3 -m evaluation.study run MANIFEST.json FORMAL_RUN_DIR

# 中断后继续相同配置的剩余运行
python3 -m evaluation.study run MANIFEST.json FORMAL_RUN_DIR --resume

# 先获得数值和标签得分，再生成语义复核表
python3 -m evaluation.study score MANIFEST.json RUN_DIR
python3 -m evaluation.study review MANIFEST.json RUN_DIR REVIEW.json

# 读者对照模块输出与原文完成 REVIEW.json 后重新打分
python3 -m evaluation.study score MANIFEST.json RUN_DIR --review REVIEW.json
```

模型设置和费用上限见 [Module C 说明](../module_c/README.md#模型与费用)。四个真实模型条件为直接提示、完整模块、移除可比性检查、移除算术检查。每个题组各跑五次，30 × 4 × 5 共 600 次模块运行。一次模块运行可能调用模型多次。真实模型小规模联调可加 `--pilot --repeats 1`。每次调用的耗时、可获得的 token 数及估算费用保存在对应的 `runs/*.json`。恢复前会检查输入、代码和模型设置摘要。预算守卫启用时也会核对成员、预算上限、输入 token 上界和账本位置摘要。保存的配置只含账本路径的哈希。成功与失败记录均保留。若在远端请求返回且本地落盘前中断，恢复会重做该次请求。

复核表逐项记录 `covered`（输出是否回答该项）与 `correct`（回答是否正确）。逐条对照论文原文和来源页，核查每个生成声明的 `supported`（其引文是否支持该声明）。读者还应检查输出表格。空答案的覆盖率为零，空声明集合的证据支持率无分母。复核表绑定具体输出，漏填布尔标签或修改声明会报错。

`scores.json` 同时保存每次运行、每题、每个 split 和条件的结果。先平均同题的重复运行，再按题组等权平均，缺少分母的指标保留为 `null`。未完成语义复核时，汇总的项目准确率、覆盖率和证据支持率标为待评。漏掉的答案或运算对相应指标贡献零分，原始错误及分母可追查。`unsafe_differences` 单独计数不可比行对给出的差值以及零基线上给出的相对百分比。

四条件齐全时，`paired_differences` 按相同问题计算完整模块相对每个对照条件的百分点差。每个差都列出双方有分数的题组数。至少两组时，固定随机种子，以整题为单位有放回重抽 2,000 次，给出百分位区间。`per_run.errors` 列出错误层级、行对和期望值等细节，`failed_model_calls` 也会保留模块从中恢复的模型调用错误。
