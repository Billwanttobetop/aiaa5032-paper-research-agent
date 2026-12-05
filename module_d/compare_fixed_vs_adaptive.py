"""固定流程 vs 自适应流程：同一套 A/B/C，只换 D。

用法（项目根目录）：
    python3 -B -m module_d.compare_fixed_vs_adaptive

两组实验：
1. 仓库自带的四个案例 —— 看自适应会不会在已经 ok 的案例上多花调用；
2. 一个"两步检索"的 B —— 第一次空手、第二次给证据，看补检能不能把
   unknown 救成 mismatched。这正是 D README 里要求的联调场景。
"""

from __future__ import annotations

import json
from pathlib import Path

from paper_agent.contracts import SearchResult
from paper_agent.runtime import build_agent

from . import build_adaptive_controller, build_fixed_controller

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "examples" / "full10.json"


def _run(factory, corpus, question, paper_ids, search_factory=None):
    agent = build_agent(corpus, search_factory=search_factory, controller_factory=factory)
    out = agent.answer_question(question, paper_ids)
    budget = out.get("budget", {})
    searches = budget.get("searches", sum(1 for s in out["trace"] if s["tool"].startswith("B.")))
    rounds = budget.get("rounds", sum(1 for s in out["trace"] if s["tool"].startswith("C.")))
    row = (out.get("comparison") or {}).get("result_table") or [{}]
    return {
        "status": out["status"],
        "stop": out.get("stop_reason", "-"),
        "searches": searches,
        "rounds": rounds,
        "label": row[0].get("label", "-"),
        "follow": len(out["follow_up_questions"]),
    }


def two_step_search(case):
    """第一次检索空手，第二次返回该案例的命中证据。"""
    class TwoStepSearch:
        def __init__(self, corpus, store):
            self.store = store
            self.calls = 0

        def search_evidence(self, question, paper_ids, top_k=5):
            self.calls += 1
            if self.calls == 1:
                return SearchResult([], list(paper_ids), [], "initial")
            records = [self.store.get_evidence(hit["evidence_id"]) for hit in case["hits"][:top_k]]
            return SearchResult(records, [], [], "follow_up")

    return TwoStepSearch


def main() -> None:
    corpus = json.loads(CORPUS.read_text(encoding="utf-8"))
    cases = {case["id"]: case for case in corpus["cases"]}

    print("A/B/C 相同，只替换 D：fixed = 一次检索后直接返回，adaptive = 有界补检。")
    print(f"{'case':<16}{'controller':<11}{'status':<9}{'stop':<13}"
          f"{'search':>7}{'cmp':>4}{'label':>12}{'follow':>7}")
    for case_id in ("methods", "base-new", "needs-review", "caption"):
        case = cases[case_id]
        for name, factory in (("fixed", build_fixed_controller),
                              ("adaptive", build_adaptive_controller)):
            r = _run(factory, corpus, case["question"], case["paper_ids"])
            print(f"{case_id:<16}{name:<10}{r['status']:<9}{r['stop']:<13}"
                  f"{r['searches']:>7}{r['rounds']:>4}{r['label']:>12}{r['follow']:>7}")

    print("\n两步检索的 B（第一次空手，第二次给证据）：")
    case = cases["base-new"]
    print(f"{'controller':<11}{'status':<9}{'stop':<13}{'search':>7}{'cmp':>4}"
          f"{'label':>12}{'follow':>7}")
    for name, factory in (("fixed", build_fixed_controller),
                          ("adaptive", build_adaptive_controller)):
        r = _run(factory, corpus, case["question"], case["paper_ids"],
                 search_factory=two_step_search(case))
        print(f"{name:<10}{r['status']:<9}{r['stop']:<13}{r['searches']:>7}"
              f"{r['rounds']:>4}{r['label']:>12}{r['follow']:>7}")


if __name__ == "__main__":
    main()
