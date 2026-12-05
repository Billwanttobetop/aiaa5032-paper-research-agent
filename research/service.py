"""检索编排：按深度决定查几轮、什么时候停、什么时候换角度。

返回结构固定，工具端靠它展示"查了什么、为什么停"。
"""

from __future__ import annotations

import time
import re

from . import depth as depth_mod
from . import provider
from paper_agent.tracing import trace_step

DEFAULT_MAX_QUERIES = 4
DEFAULT_MAX_RESULTS = 30
NEW_RATE_FLOOR = 0.3


def _dedupe(results: list[dict]) -> list[dict]:
    seen, out = set(), []
    for item in results:
        title=re.split(r"\s+-\s+(?:Skip|Several features|Access)|\s+\|\s+",item.get("title") or "",maxsplit=1)[0].strip()
        keys={"id:"+item["work_id"]} if item.get("work_id") else set()
        if item.get("doi"):keys.add("doi:"+item["doi"].lower().removeprefix("https://doi.org/"))
        if title:keys.add("title:"+re.sub(r"\W+","",title).casefold())
        if keys&seen:
            continue
        seen.update(keys)
        out.append({**item,"title":title})
    return out


def _fallback_sub_queries(query: str) -> list[str]:
    base = query.lower()
    out = []
    for suffix in ("benchmark", "recent advances", "taxonomy"):
        candidate = f"{query} {suffix}"
        if suffix not in base:
            out.append(candidate)
    return out


def run(query: str, llm=None, depth: str = "auto",
        max_queries: int = DEFAULT_MAX_QUERIES,
        max_results: int = DEFAULT_MAX_RESULTS,
        per_page: int = 10, seed_title: str = "", review=None) -> dict:
    started = time.perf_counter()
    live_trace = []
    with trace_step(live_trace, "D.decide_depth", query=query) as event:
        decision = depth_mod.decide((f"已有论文：{seed_title}\n调研要求：{query}" if seed_title else query), llm=llm, override=depth)
        event["outputs"] = decision
    search_query = decision.get("search_query") or seed_title or query
    plan = [search_query]
    if decision["depth"] == "deep":
        subs = decision.get("sub_queries") or _fallback_sub_queries(search_query)
        plan.extend(s for s in subs if s.strip().lower() != search_query.strip().lower())
    plan = list(dict.fromkeys(s.strip() for s in plan if s.strip()))
    plan = plan[:max_queries]

    trace: list[dict] = []
    collected: list[dict] = []
    stop_reason = "done"
    total_pool = 0
    error = None
    request_attempts = 0
    analysis=None

    for index, q in enumerate(plan, start=1):
        if index > 1:
            with trace_step(live_trace, "D.branch", query=q) as event:
                event["outputs"] = {"reason":"按调研计划扩展一个相关角度", "remaining_queries":max_queries-index}
        try:
            with trace_step(live_trace, "S.search", query=q, per_page=per_page) as event:
                hit = provider.search(q, per_page=per_page, ori_question=query)
                attempts=hit.get("attempts",1)
                request_attempts+=attempts
                total=hit.get("total") if hit.get("total") is not None else len(hit["results"])
                event["outputs"] = {"hits":len(hit["results"]), "pool":total,"request_attempts":attempts,"engine":hit.get("engine","openalex")}
        except RuntimeError as exc:
            cause=exc
            while cause.__cause__ is not None and getattr(cause,'code',None) is None: cause=cause.__cause__
            error={"code":getattr(cause,"code","search_error"),"http_status":getattr(cause,"http_status",None),
                   "retry_after":getattr(cause,"retry_after",None),"message":str(cause)[:180]}
            request_attempts+=getattr(cause,"attempts",1)
            trace.append({"step": index, "query": q, "hits": 0, "new": 0,
                          "note": str(exc)[:80], "status": "error"})
            stop_reason = "search_error"
            break
        before = len(collected)
        collected = _dedupe(collected + hit["results"])
        added = len(collected) - before
        event["outputs"].update(new=added, collected=len(collected))
        hit_total = hit.get("total") if hit.get("total") is not None else len(hit["results"])
        total_pool = max(total_pool, hit_total)
        trace.append({"step": index, "query": q, "hits": len(hit["results"]),
                      "new": added, "note": f"pool≈{hit_total}", "status": "ok"})

        if review is not None and index<=2 and collected:
            analysis=review(collected,query,decision["depth"])
            coverage=(analysis or {}).get("coverage",{})
            if coverage and not coverage.get("needs_more") and (decision["depth"]=="quick" or index>=2):
                stop_reason="coverage_satisfied"
                break
            if coverage.get("needs_more") and len(plan)<max_queries:
                targeted=(search_query+" research problem method abstract")[:128]
                if targeted not in plan:
                    plan.insert(index,targeted)

        if len(collected) >= max_results:
            stop_reason = "budget"
            break
        if index >= 2 and added / max(len(hit["results"]), 1) < NEW_RATE_FLOOR:
            stop_reason = "no_new"
            break
    if stop_reason == "done" and decision["depth"] == "deep" and len(trace) >= max_queries:
        stop_reason = "budget"

    # 优先用检索器自己的相关性分；OpenAlex 回退时用引用数
    results = sorted(collected, key=lambda r: (
        -(r.get("rerank_score") or 0),
        -(r.get("cited_by") or 0),
        r.get("title") or ""))
    return {
        "query": query,
        "depth": decision["depth"],
        "reason": decision["reason"],
        "plan": plan,
        "trace": trace,
        "results": results[:max_results],
        "pool": total_pool,
        "stop_reason": stop_reason,
        "error":error,
        "partial_results":bool(error and collected),
        "analysis":analysis,
        "budget": {"queries": len(trace), "max_queries": max_queries,"http_attempts":request_attempts},
        "elapsed": round(time.perf_counter() - started, 2),
    }
