# Module B · Full10 证据检索

本目录接入 AIAA5032 团队项目。D 通过 `module_b.build_search(corpus, store)` 取得检索器。B 从 A 的 Full10 记录中选择证据，C 和 D 继续使用相同的论文 ID、页码、版本及原文。

## 接入已有团队仓库

在包含 `module_a/`、`module_b/`、`paper_agent/` 的项目根目录接入。把交付包中的文件按相对路径加入团队分支，保留仓库已有的 `module_b/__init__.py` 与 `module_b/test_contract.py`。这两个文件沿用团队原版。若团队已修改 `module_b/adapter.py`，请对照合并其中的工厂分派，保留其他成员的改动。

共享文件仅涉及 `.github/workflows/test.yml`。团队原版 CI 的 setup-python 后增加以下一步；若现有工作流有其他更新，保留其余步骤，只加入这个安装命令：

```yaml
      - run: python -m pip install -r module_b/requirements.txt
```

在项目根目录执行：

```sh
python -m pip install -r module_b/requirements.txt
python -B -m unittest discover -v
python -B -m paper_agent ask --paper arxiv_2210_01253 --kind lookup --question "What bird example illustrates the motivation for complementary views in Figure 1?"
```

默认 Baseline 可离线运行。上述问题的首条来源为论文第 1 页的 `arxiv_2210_01253::fig_000::ev_caption`。D 的 trace 中可见 `B.search_evidence` 与 `tfidf_baseline`。在团队分支评审时，可用 `git diff --stat` 检查已有文件，用 `git status --short` 检查新增文件。

## 调用约定

`search_evidence(question, paper_ids, top_k=5)` 返回团队的 SearchResult。五条是所有选定论文合计的名额。字段 evidence 保存 A 的原始记录及排名分数；no_evidence 和 excluded_by_budget 分别记录无合格候选或受名额限制的论文。表格数值通过 A 的 value_evidence_ids 关联到实验条件。

|文件|作用|
|---|---|
|adapter.py|Full10 检索工厂，保留旧 fixture 兼容路径|
|index.py|从 A 建立带段落、图注、表头和实验条件的 TF-IDF 索引|
|retriever.py|原问/改写相似度、章节加分、阈值与跨论文名额|
|variants.py|翻译、单次英文改写、共享缓存、预算和回退|
|requirements.txt|Python 3.10 与 3.13 使用的数值计算依赖|
|test_ranked.py|排序、缓存、边界和真实 Full10 集成回归|
|evaluation.py、benchmark/|复现实验、继续人工核验以及独立测试|

通过环境变量 `AIAA_B_METHOD` 选择 Baseline、Rewrite、Section 或 Combined。中文问题须有共享译文缓存或可用的模型服务；缺译文时返回 translation_unavailable。英文缺改写时使用原问并标记 original_fallback。B 可复用 C 的模型客户端与预算账本。离线重放使用相同的 AIAA_B_BATCH 和 AIAA_B_CACHE；启用 live 模式见 variants.py 的 from_environment 和团队 module_c/model.py 的账户配置。

## 交给评测同学

benchmark/queries.jsonl 和 benchmark/qrels/dev.tsv 是 20 个开发题组及其草稿正标注。review.jsonl 提供 57 条带页码、来源、理由和审核栏的记录，供 A 与标注同学逐条核验。D 独立准备 held-out 测试集。用新输出目录运行初步评测：

```sh
python -B -m module_b.evaluation --phase pilot --out b-pilot-run1
```

已记录的离线参考成绩为 Hit@5 60%、相关论文覆盖率 47.5%、完整覆盖率 35%。两种启用改写的策略在这批问题上全部回退。正式评测需要审核通过的标注、真实改写批次和独立试题。



设置 `AIAA_B_METHOD=SourceAware` 可按问题与来源类型调整排序。默认 Baseline 及 Proposal 的四种对照维持原设置。[逐题对比和局限](results/sourceaware/README.md)
