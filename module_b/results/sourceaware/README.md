# SourceAware 与 Baseline 的开发集配对比较

两种方法复用同一 Full10 索引、20 个开发组、草稿 qrels、全局五条和正词汇分门槛。逐题结果见 dev-comparison.csv，每道题各有两行，ids 按返回次序排列。没有调用模型。每题先比较两个方法的 paper_coverage，再分别对 hit、paper_coverage、complete 按题平均。

SourceAware 是四个 Proposal 条件之外的可选扩展。明确的 Figure 编号与来源图注起始编号一致时加 0.25；无显式数值/图表意图的解释题，将单元格、图注及图类记录的词汇得分乘 0.35，以减少表格及图注挤占正文名额。规则只读问题和 A 的来源类型及图注。词汇分为零的候选仍淘汰。参数为开发试验值。多意图或复杂图号仍可能误判。

|开发集指标|Baseline|SourceAware|
|---|---:|---:|
|Hit@5|60%|70%|
|Relevant Paper Coverage@5|47.5%|55%|
|Complete Paper Coverage@5|35%|40%|

dev-01 从未命中变为命中 CoOp 第 2 页图注；dev-08 从未命中变为命中两篇中的一篇。其余 18 题的三项指标相同，部分候选顺序有变化。5 道图注题均完整命中；10 道方法题至少命中从 4 变 5，完整命中均为 1；5 道结果题完整命中均为 2。这批题参与了错误分析和规则开发，57 条候选正标注仍待人工核验。正式结论需要独立 held-out 和已审核 qrels。

默认继续使用 Baseline。启用方式示例：

```sh
AIAA_B_METHOD=SourceAware python -B -m paper_agent ask --paper arxiv_2109_01134 --kind lookup --question "What does the first figure contrast about prompt engineering and context optimization?"
```

检查 B.search_evidence 的 strategy 为 tfidf_sourceaware。也可在 corpus["module_b"]["method"] 设置 SourceAware。保留默认模式可复现旧实验。
