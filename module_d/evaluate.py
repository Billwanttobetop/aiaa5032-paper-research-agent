"""编排策略的离线消融评测。

不联网、不调用外部模型：用 Full10 语料跑固定流程、自适应、上界变体和两条补检路径的消融，
比较任务完成率、调用成本、浪费率和耗时。

    ../.venv/bin/python -B -m module_d.evaluate
    ../.venv/bin/python -B -m module_d.evaluate --repeats 2 --out ../docs/eval_results.json
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
import statistics
import time

from paper_agent.runtime import build_agent

from . import build_adaptive_controller, build_fixed_controller
from .adaptive import AdaptiveController


ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "module_d" / "eval_cases.json"
CORPUS = ROOT / "examples" / "full10.json"


def _adaptive(**kwargs):
    return lambda store, search, compare: AdaptiveController(store, search, compare, **kwargs)


POLICIES = {
    "fixed": ("固定流程", build_fixed_controller),
    "adaptive": ("自适应（默认）", build_adaptive_controller),
    "bounds-1": ("自适应：1 轮（不补检）", _adaptive(max_rounds=1)),
    "refill-only": ("仅精确回查", _adaptive(allow_search=False)),
    "search-only": ("仅有界检索", _adaptive(allow_refill=False)),
}


def run_case(agent, case: dict) -> dict:
    started = time.perf_counter()
    try:
        out = agent.answer_question(case["question"], case["paper_ids"])
        trace = out.get("trace") or []
        tools = [event.get("tool") for event in trace]
        searches = tools.count("B.search_evidence")
        refills = tools.count("A.get_evidence")
        compares = tools.count("C.compare_papers")
        waste = sum(1 for event in trace
                    if event.get("tool") == "B.search_evidence"
                    and (event.get("outputs") or {}).get("new_evidence") == 0)
        follows = out.get("follow_up_questions") or []
        return {
            "status": out.get("status"),
            "stop_reason": out.get("stop_reason"),
            "follow": len(follows),
            "searches": searches,
            "refills": refills,
            "compares": compares,
            "calls": len(trace),
            "waste": waste,
            "elapsed": round(time.perf_counter() - started, 3),
            "ok": out.get("status") == "ok" and not follows,
        }
    except Exception as exc:  # 单题失败不应中断整轮评测
        return {
            "status": "error", "stop_reason": "exception", "error": str(exc)[:160],
            "follow": 0, "searches": 0, "refills": 0, "compares": 0,
            "calls": 0, "waste": 0, "elapsed": round(time.perf_counter() - started, 3),
            "ok": False,
        }


def aggregate(rows: list[dict]) -> dict:
    if not rows:
        return {}
    n = len(rows)
    return {
        "n": n,
        "ok_rate": round(sum(row["ok"] for row in rows) / n, 3),
        "avg_calls": round(statistics.mean(row["calls"] for row in rows), 2),
        "avg_searches": round(statistics.mean(row["searches"] for row in rows), 2),
        "avg_refills": round(statistics.mean(row["refills"] for row in rows), 2),
        "avg_compares": round(statistics.mean(row["compares"] for row in rows), 2),
        "waste_rate": round(sum(row["waste"] for row in rows) / max(1, sum(row["searches"] for row in rows)), 3),
        "avg_elapsed": round(statistics.mean(row["elapsed"] for row in rows), 2),
        "stops": dict(Counter(row["stop_reason"] or "?" for row in rows)),
    }


def markdown(results: list[dict], cases: list[dict]) -> str:
    types = {case["id"]: case["type"] for case in cases}
    lines = ["| 策略 | n | 完成率 | 平均调用 | 检索 | 回查 | 比较 | 浪费率 | 平均耗时(s) | 停止原因 |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    order = []
    for row in results:
        if row["policy"] not in order:
            order.append(row["policy"])
    for policy in order:
        rows = [row for row in results if row["policy"] == policy]
        agg = aggregate(rows)
        label = rows[0]["label"]
        stops = " / ".join(f"{key}:{value}" for key, value in sorted(agg["stops"].items()))
        lines.append(f"| {label} | {agg['n']} | {agg['ok_rate']:.0%} | {agg['avg_calls']} | "
                     f"{agg['avg_searches']} | {agg['avg_refills']} | {agg['avg_compares']} | "
                     f"{agg['waste_rate']:.0%} | {agg['avg_elapsed']} | {stops} |")
    lines.append("")
    lines.append("| 策略 | 类型 | n | 完成率 | 平均调用 | 平均回查 | 平均检索 |")
    lines.append("|---|---|---|---|---|---|---|")
    for policy in order:
        for kind in ("lookup", "method", "result"):
            rows = [row for row in results if row["policy"] == policy and types.get(row["case"]) == kind]
            if not rows:
                continue
            agg = aggregate(rows)
            lines.append(f"| {rows[0]['label']} | {kind} | {agg['n']} | {agg['ok_rate']:.0%} | "
                         f"{agg['avg_calls']} | {agg['avg_refills']} | {agg['avg_searches']} |")
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Offline ablation of the orchestration policies.")
    parser.add_argument("--repeats", type=int, default=1, help="重复次数（默认 1）")
    parser.add_argument("--policies", default="", help="逗号分隔，默认全部")
    parser.add_argument("--out", default=str(ROOT.parent / "docs" / "eval_results.json"))
    args = parser.parse_args(argv)
    if not 1 <= args.repeats <= 5:
        parser.error("--repeats 需在 1–5 之间")

    cases = json.loads(CASES.read_text(encoding="utf-8"))["cases"]
    corpus = json.loads(CORPUS.read_text(encoding="utf-8"))
    wanted = [name.strip() for name in args.policies.split(",") if name.strip()] or list(POLICIES)
    unknown = [name for name in wanted if name not in POLICIES]
    if unknown:
        parser.error("未知策略: " + ", ".join(unknown))

    results = []
    for policy in wanted:
        label, factory = POLICIES[policy]
        agent = build_agent(corpus, controller_factory=factory)
        for case in cases:
            for repeat in range(args.repeats):
                row = run_case(agent, case)
                results.append({"policy": policy, "label": label, "case": case["id"],
                                "type": case["type"], "repeat": repeat, **row})
        print(f"[done] {label}", flush=True)

    payload = {"cases": cases, "results": results}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    table = markdown(results, cases)
    print()
    print(table)
    print()
    print(f"已写入 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
