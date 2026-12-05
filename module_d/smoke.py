"""A/B/C/D 端到端冒烟测试。

集大成时先跑这一条：三类任务（查原文 / 比较方法 / 比较数值）各走一遍，
固定与自适应两种调度都跑，检查返回结构、引用是否都能落到证据、trace 是否完整。

    python3 -B -m module_d.smoke

任何一项失败返回非零退出码，可直接放进合并前的检查清单。
"""

from __future__ import annotations

import json
from pathlib import Path

from paper_agent.runtime import build_agent

from . import build_adaptive_controller, build_fixed_controller
from .demo_queries import question

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "examples" / "full10.json"

REQUIRED = {"status", "mode", "question", "paper_ids", "answer", "sources",
            "follow_up_questions", "trace", "comparison"}

# 三类任务各取一个官方案例
TASKS = [("lookup", "caption"), ("method", "methods"), ("result", "base-new")]


def _check(out: dict) -> list[str]:
    problems = []
    missing = REQUIRED - set(out)
    if missing:
        problems.append("missing keys: " + ", ".join(sorted(missing)))
    if not str(out.get("answer", "")).strip():
        problems.append("empty answer")
    if not out.get("trace"):
        problems.append("empty trace")
    sources = out.get("sources") or []
    if not sources:
        problems.append("no evidence returned by live retrieval")
    for src in sources:
        if not src.get("evidence_id") or src.get("page") is None:
            problems.append("source lacks evidence_id or page")
            break
    comparison = out.get("comparison")
    if comparison:
        cited = {s.get("evidence_id") for s in (comparison.get("sources") or sources)}
        for claim in comparison.get("claims", []):
            absent = [e for e in claim.get("evidence_ids", []) if e not in cited]
            if absent:
                problems.append("claim cites evidence absent from sources: " + ", ".join(absent))
                break
    return problems


def main() -> int:
    corpus = json.loads(CORPUS.read_text(encoding="utf-8"))
    cases = {case["id"]: case for case in corpus["cases"]}

    print(f"{'task':<9}{'case':<13}{'controller':<11}{'status':<9}{'stop':<13}"
          f"{'src':>4}{'trace':>6}{'follow':>7}  result")
    failures = 0
    for task, case_id in TASKS:
        case = cases[case_id]
        for name, factory in (("fixed", build_fixed_controller),
                              ("adaptive", build_adaptive_controller)):
            agent = build_agent(corpus, controller_factory=factory)
            out = agent.answer_question(question(case), case["paper_ids"])
            problems = _check(out)
            failures += bool(problems)
            print(f"{task:<9}{case_id:<13}{name:<11}{out['status']:<9}"
                  f"{out.get('stop_reason', '-'):<13}{len(out['sources']):>4}"
                  f"{len(out['trace']):>6}{len(out['follow_up_questions']):>7}  "
                  f"{'PASS' if not problems else 'FAIL: ' + '; '.join(problems)}")

    print(f"\n{6 - failures}/6 passed")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
