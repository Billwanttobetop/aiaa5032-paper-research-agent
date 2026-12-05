"""D's reading adapter: chosen documents remain the actual scope of retrieval."""
import re
from paper_agent.tracing import trace_step


def read_one(agent, question, paper_id):
    run=agent.answer_question(question,[paper_id])
    bundle=agent.store.get_paper(paper_id)
    if run.get("sources") or run.get("comparison") is not None or bundle.card.get("provider")!="local_text": return run
    # A selected note is available even when B has no cross-language lexical hit.
    # Return explicitly unranked source fragments, never claim that B found them.
    trace=run["trace"]
    with trace_step(trace,"D.read_selected_note",paper_id=paper_id) as event:
        event["outputs"]={"reason":"检索未命中，按用户明确选择读取笔记原文", "max_fragments":3}
    sources=[]
    for ref in bundle.evidence_ids[:3]:
        with trace_step(trace,"A.get_evidence",evidence_id=ref) as event:
            source=agent.store.get_evidence(ref);sources.append(source)
            event["outputs"]={"evidence_id":ref,"page":source["page"],"kind":source["source_kind"]}
    run.update(sources=sources,status="ok",stop_reason="selected_note",follow_up_questions=[],
        answer="检索没有找到直接匹配，以下是所选笔记的原文片段，尚未确认是否解答了问题：\n\n"+
        "\n\n".join("> "+s["text"][:2000].replace("\n","\n> ") for s in sources))
    return run


def wants_related_papers(text):
    return bool(re.search(r"(?:找|搜|检索|推荐).{0,20}(?:论文|文献|研究)|(?:find|search|recommend).{0,35}(?:papers|literature)|(?:related|similar) papers",text,re.I))


def answer_selected(agent, question, paper_ids):
    text = question if isinstance(question,str) else question["text"]
    comparison = re.search(r"比较|对比|区别|异同|差异|compare|contrast|difference",text,re.I)
    if comparison and isinstance(question,str):
        numeric = re.search(r"accuracy|scores?|percent|numeric|数值|准确率|得分|百分点|\d+\.\d+",text,re.I)
        if not numeric:
            fields=[]
            for field,pattern in [("method",r"method|prompt|learn|train|architecture|方法|训练|提示|架构"),
                                  ("datasets",r"dataset|数据集"),("metrics",r"metric|指标"),
                                  ("research_problem",r"research problem|研究问题")]:
                if re.search(pattern,text,re.I): fields.append(field)
            question={"text":text,"kind":"method","fields":fields or ["method"]}
    if len(paper_ids)==1 or comparison or isinstance(question,dict):
        return read_one(agent,question,paper_ids[0]) if len(paper_ids)==1 and not comparison else agent.answer_question(question,paper_ids)
    runs = [read_one(agent,{"text":text,"kind":"lookup"},pid) for pid in paper_ids]
    sources = {s["evidence_id"]:s for run in runs for s in run.get("sources",[])}
    sections=[]
    for pid,run in zip(paper_ids,runs):
        title=agent.store.get_paper(pid).card["title"]
        passages=[]
        for source in run.get("sources",[])[:2]:
            body=source.get("text") or source.get("caption") or source.get("description") or ""
            if body: passages.append("> "+body[:1600].replace("\n","\n> "))
        sections.append("### "+title+"\n\n"+("\n\n".join(passages) or "暂未找到支持当前问题的内容。"))
    return {"status":"ok" if all(r["status"]=="ok" for r in runs) else "partial",
            "mode":"selected_reading","stop_reason":"done" if all(r["status"]=="ok" for r in runs) else "partial",
            "answer":"以下是所选文件中与问题相关的原文摘录：\n\n"+"\n\n".join(sections),
            "sources":list(sources.values()),"trace":[t for run in runs for t in run.get("trace",[])],
            "follow_up_questions":[q for run in runs for q in run.get("follow_up_questions",[])],
            "budget":{"searches":sum(r.get("budget",{}).get("searches",1) for r in runs),"rounds":0},"comparison":None}
