"""Module D · 自适应控制器。

与固定流程的区别只有一处：C 返回 partial / unknown 时，D 不直接把待查项丢给用户，
而是按"缺哪篇补哪篇、缺什么查什么"做**有界**补检，再把新证据连同原来的问题送回 C。

边界是明确的：
- 最多 max_rounds 轮比较（默认 2）；
- 最多 max_searches 次检索（默认 3）；
- 检索没有新证据就停（no_progress），不空转；
- 每轮都用 trace_step 记录；回答前核验 claim 的引用是否都在 sources 里。
"""

from __future__ import annotations

from paper_agent.contracts import ComparePapers, Controller, EvidenceSearch, PaperStore
from paper_agent.tracing import trace_step

from .adapter import _excerpt, _request


class AdaptiveController:
    """A bounded follow-up loop around the same A/B/C calls as the fixed controller."""

    def __init__(self, store: PaperStore, search: EvidenceSearch, compare: ComparePapers,
                 max_rounds: int = 2, max_searches: int = 3,
                 allow_refill: bool = True, allow_search: bool = True) -> None:
        self.store = store
        self.search = search
        self.compare = compare
        self.max_rounds = max_rounds
        self.max_searches = max_searches
        self.allow_refill = allow_refill
        self.allow_search = allow_search

    # ------------------------------------------------------------------
    def answer_question(self, question: str | dict, paper_ids: list[str]) -> dict:
        request, text, lookup = _request(question, paper_ids)

        trace: list[dict] = []
        cards: list[dict] = []
        rows: list[dict] = []
        for paper_id in paper_ids:
            with trace_step(trace, "A.get_paper", paper_id=paper_id) as event:
                bundle = self.store.get_paper(paper_id)
                cards.append(bundle.card)
                rows.extend(bundle.rows)
                if bundle.card.get("provider") == "module_a_full10":
                    event["outputs"] = {"row_count": len(bundle.rows),
                                        "evidence_count": len(bundle.evidence_ids),
                                        "source_version": bundle.card["source_version"]}
                else:
                    event["outputs"] = {"row_ids": [r["row_id"] for r in bundle.rows],
                                        "evidence_ids": bundle.evidence_ids}

        evidence: dict[str, dict] = {}
        state = {"searches": 0}

        def add(records: list[dict]) -> int:
            before = len(evidence)
            for rec in records:
                evidence.setdefault(rec["evidence_id"], rec)
            return len(evidence) - before

        def run_search(query: str, ids: list[str], top_k: int = 5):
            if state["searches"]:
                with trace_step([], "D.follow_up", query=query, paper_ids=ids) as decision:
                    decision["outputs"] = {"reason":"当前证据仍缺少回答或核验条件，按待查项补检",
                                            "remaining_searches":self.max_searches-state["searches"]}
            state["searches"] += 1
            with trace_step(trace, "B.search_evidence", question=query,
                            paper_ids=ids, top_k=top_k) as event:
                hits = self.search.search_evidence(query, ids, top_k)
                added = add(hits.evidence)
                event["outputs"] = {"evidence_ids": [s["evidence_id"] for s in hits.evidence],
                                    "strategy": hits.strategy,
                                    "no_evidence": hits.no_evidence,
                                    "excluded_by_budget": hits.excluded_by_budget,
                                    "new_evidence": added}
            return hits, added

        hits, _ = run_search(text, paper_ids, 5)
        missing = list(dict.fromkeys([*hits.no_evidence, *hits.excluded_by_budget]))
        stop_reason = ""

        # Follow-ups fill missing conditions for the original numeric targets.
        # Newly found unrelated table cells must not silently add comparison pairs.
        scope_request = request if isinstance(request,dict) else {}
        if (not lookup and scope_request.get("kind") != "method" and "pairs" not in scope_request
                and cards and all(c.get("provider") == "module_a_full10" for c in cards)):
            initial_ids = set(evidence)
            targets = [r for r in rows if initial_ids.intersection(r.get("value_evidence_ids", []))]
            if targets:
                rows = targets

        # ---- 单篇摘录 ---------------------------------------------------
        if lookup:
            stop_reason = "done"
            excerpts = self._excerpts(evidence)
            while not excerpts and missing and state["searches"] < self.max_searches and self.allow_search:
                pid = missing.pop(0)
                more, added = run_search(f"Find evidence for {pid} addressing: {text}", [pid], 5)
                if added == 0:
                    stop_reason = "no_progress"
                    break
                excerpts = self._excerpts(evidence)
                missing = list(dict.fromkeys([*missing, *more.no_evidence]))
            if not excerpts and not stop_reason:
                stop_reason = "no_progress"
            return self._lookup_answer(request, text, paper_ids, trace, evidence,
                                       hits, excerpts, missing, stop_reason, state["searches"])

        # ---- 比较：有界补检循环 -----------------------------------------
        result = None
        rounds = 0
        while rounds < self.max_rounds:
            rounds += 1
            row_trace = ({"available_rows": len(rows)} if rows and rows[0].get("paper_id")
                         else {"row_ids": [r["row_id"] for r in rows]})
            with trace_step(trace, "C.compare_papers", question=request, paper_ids=paper_ids,
                            evidence_ids=[e["evidence_id"] for e in evidence.values()],
                            **row_trace) as event:
                result = self.compare(request, cards, list(evidence.values()), rows)
                event["outputs"] = {"comparison_status": result["status"]}
                if "input_scope" in result:
                    event["outputs"]["selected_row_ids"] = result["input_scope"]["selected_row_ids"]

            citation_issues = self._citation_issues(result)
            if citation_issues:
                result.setdefault("issues", []).extend(citation_issues)

            if result["status"] == "ok" and not citation_issues:
                stop_reason = "done"
                break

            # C can request a named card field whose exact A references are
            # already known. Resolve those references before another fuzzy search.
            # This uses A's public API and leaves both B ranking and C checks intact.
            follow = result.get("follow_up_questions") or []
            refs = []
            for card in cards:
                if card.get("provider") != "module_a_full10": continue
                for name, field in card.get("fields", {}).items():
                    if not isinstance(field, dict): continue
                    if not any(f"{card['paper_id']}.{name}" in q for q in follow): continue
                    refs.extend(e for e in field.get("evidence_ids", []) if e not in evidence)
            # A result row also declares exact references for its experimental
            # conditions. C's unknown check can mean those references were not
            # retrieved, rather than that A lacks the condition itself.
            row_index={row["row_id"]:row for row in rows}
            for pair in result.get("result_table",[]):
                for name,check in pair.get("checks",{}).items():
                    if check.get("status")!="unknown": continue
                    for row_id in check.get("unresolved_rows",[]):
                        row=row_index.get(row_id,{})
                        field=(row.get("settings") or {}).get(name,row.get(name))
                        if isinstance(field,dict) and field.get("status")=="known":
                            refs.extend(e for e in field.get("evidence_ids",[]) if e not in evidence)
            refs = list(dict.fromkeys(refs))[:8]
            if refs and rounds < self.max_rounds and self.allow_refill:
                with trace_step([], "D.follow_up", evidence_ids=refs) as decision:
                    decision["outputs"] = {"reason":"C 指出字段缺原文支持；按 A 的结构化引用精确回查", "remaining_rounds":self.max_rounds-rounds}
                for ref in refs:
                    with trace_step(trace, "A.get_evidence", evidence_id=ref) as event:
                        record = self.store.get_evidence(ref)
                        add([record])
                        event["outputs"] = {"evidence_id":ref,"page":record["page"],"paper_id":record["paper_id"]}
                continue

            if state["searches"] >= self.max_searches or not self.allow_search:
                stop_reason = "budget"
                break

            if missing:
                pid = missing.pop(0)
                more, added = run_search(f"Find evidence for {pid} addressing: {text}", [pid], 5)
                missing = list(dict.fromkeys([*missing, *more.no_evidence, *more.excluded_by_budget]))
            else:
                follow = result.get("follow_up_questions") or []
                if not follow:
                    stop_reason = "no_follow_up"
                    break
                more, added = run_search(follow[0], paper_ids, 5)

            if added == 0:
                stop_reason = "no_progress"
                break
        else:
            stop_reason = "max_rounds"

        return self._comparison_answer(request, paper_ids, trace, result, evidence, state,
                                       rounds, stop_reason)

    # ------------------------------------------------------------------
    @staticmethod
    def _excerpts(evidence: dict[str, dict]) -> list[str]:
        return [item for rec in evidence.values() if (item := _excerpt(rec))]

    @staticmethod
    def _citation_issues(result: dict) -> list[str]:
        sources = result.get("sources") or []
        source_ids = {s.get("evidence_id") for s in sources}
        issues = []
        for claim in result.get("claims", []) or []:
            absent = [i for i in claim.get("evidence_ids", []) if i not in source_ids]
            if absent:
                issues.append("claim cites evidence absent from sources: " + ", ".join(absent))
        return issues

    # ------------------------------------------------------------------
    def _lookup_answer(self, request, text, paper_ids, trace, evidence, hits,
                       excerpts, missing, stop_reason, searches) -> dict:
        sources = list(evidence.values())
        follow: list[str] = []
        if excerpts:
            title = "Unranked source excerpts" if hits.strategy == "unranked" else "Source excerpts"
            answer = title + "\n" + "\n".join(excerpts)
            if hits.strategy == "unranked":
                follow.append(f"Check which returned passage supports an answer to: {text}")
        else:
            answer = "No readable passages were returned for this question."
            for pid in missing or paper_ids[:1]:
                follow.append(f"Find a readable passage in {pid} addressing: {text}")
        status = "partial" if follow or not excerpts else "ok"
        return self._result(status, "adaptive_loop", request, paper_ids, answer, sources,
                            follow, trace, None, searches, 0, stop_reason or "no_progress")

    def _comparison_answer(self, request, paper_ids, trace, result, evidence, state,
                           rounds, stop_reason) -> dict:
        sources = result.get("sources", list(evidence.values())) if result else list(evidence.values())
        follow = list(dict.fromkeys(result.get("follow_up_questions", []) if result else []))
        if result:
            lines = [f"{claim['text']} [{', '.join(claim['evidence_ids'])}]"
                     for claim in result.get("claims", [])
                     if claim.get("text") and claim.get("evidence_ids")]
            answer = "\n".join(lines or result.get("issues", []) or follow)
            status = "ok" if (result["status"] == "ok" and not follow and not result.get("issues")) else "partial"
        else:
            answer = "No comparison was produced."
            status = "partial"
        return self._result(status, "adaptive_loop", request, paper_ids, answer, sources,
                            follow, trace, result, state["searches"], rounds, stop_reason)

    @staticmethod
    def _result(status, mode, request, paper_ids, answer, sources, follow, trace,
                comparison, searches, rounds, stop_reason) -> dict:
        return {"status": status, "mode": mode, "question": request, "paper_ids": paper_ids,
                "answer": answer, "sources": sources, "follow_up_questions": follow,
                "trace": trace, "comparison": comparison,
                "budget": {"searches": searches, "rounds": rounds},
                "stop_reason": stop_reason}


def build_adaptive_controller(store: PaperStore, search: EvidenceSearch,
                              compare: ComparePapers) -> Controller:
    return AdaptiveController(store, search, compare)
