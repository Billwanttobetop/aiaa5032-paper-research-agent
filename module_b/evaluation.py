"""Score BEIR judgments. Keep pilot defaults distinct from development-selected parameters."""
import argparse
import csv
import hashlib
import json
import platform
import time
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean

from module_a import build_store
from paper_agent.boundaries import CheckedSearch, CheckedStore
from .index import full10_ids
from .retriever import RankedEvidenceSearch, METHODS

ROOT = Path(__file__).resolve().parent
METRICS = ("hit","paper_coverage","complete")

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def save(path,data):
    path.write_text(json.dumps(data,indent=2,ensure_ascii=False))

def metrics(evidence, labels):
    relevant = set(labels.values())
    covered = {d["paper_id"] for d in evidence[:5] if any(labels.get(key)==d["paper_id"]
               for key in [d["evidence_id"],*d.get("aliases",[])])}
    return dict(hit=int(bool(covered)),paper_coverage=len(covered)/len(relevant) if relevant else 0.,
                complete=int(bool(relevant) and covered==relevant),no_positive=not relevant)

def choose_threshold(grid):
    def preserved(row):
        zero = next(r for r in grid if r["method"]==row["method"] and r["threshold"]==0)
        return all(row[k]>=zero[k] for k in ("hit","complete"))
    return max(t for t in (0,.02,.05) if all(preserved(next(r for r in grid if
               r["threshold"]==t and r["method"]==m)) for m in ("Baseline","Rewrite")))

def choose_bonus(grid):
    return max(grid,key=lambda r:(r["complete"],r["hit"],-r["bonus"]))["bonus"]

def run(data,phase,out,freeze=None):
    labels = defaultdict(dict)
    split = "test" if phase=="test" else "dev"
    questions = [q for q in map(json.loads,(data/"queries.jsonl").read_text().splitlines())
                 if q["metadata"]["split"]==split]
    groups = [q["metadata"]["question_group"] for q in questions]
    qids = {q["_id"] for q in questions}
    if len(qids)!=20 or len(set(groups))!=20 or Counter(q["metadata"]["question_type"] for q in questions)!={
            "single":5,"method-comparison":10,"result-comparison":5}:
        raise ValueError("expected 20 unique groups and IDs, 5/10/5 task counts")
    if phase!="pilot" and any(q["metadata"]["annotation_status"]!="human-approved" for q in questions):
        raise ValueError("formal scoring requires approved labels")
    store = CheckedStore(build_store({"provider":"module_a_full10"}))
    search = RankedEvidenceSearch(store,full10_ids())
    checked = CheckedSearch(search,store)
    qrelfile=data/f"qrels/{split}.tsv"
    judgments = set()
    with qrelfile.open() as f:
        for r in csv.DictReader(f,delimiter="\t"):
            qid,key=r["query-id"],r["corpus-id"]
            if (qid,key) in judgments:
                raise ValueError("duplicate judgment")
            judgments.add((qid,key))
            if qid not in qids:
                raise ValueError(f"wrong split: {qid}")
            if float(r["score"])>0:
                labels[qid][key]=store.get_evidence(key)["paper_id"]
    for q in questions:
        meta=q["metadata"]
        if set(labels[q["_id"]].values())!=set(meta["relevant_paper_ids"]) or not set(meta["relevant_paper_ids"])<=set(meta["paper_ids"]):
            raise ValueError("inconsistent relevant paper list")
    signature=dict(versions=search.index.versions, source={p.name:digest(p) for p in ROOT.glob("*.py")},
        requirements=digest(ROOT/"requirements.txt"),batch=search.variants.batch)
    wordings = [q["text"].strip().casefold() for q in questions]
    if phase=="test":
        frozen=json.loads(freeze.read_text())
        if frozen["phase"]!="tune" or signature!=frozen["signature"] or set(groups)&set(frozen["groups"]) or set(wordings)&set(frozen["wordings"]):
            raise ValueError("held-out isolation or freeze mismatch")
    out.mkdir(parents=True,exist_ok=False)
    all_rows=[]
    def batch(stage,method,t,b):
        search.method,search.threshold,search.bonus=method,t,b
        rows=[]
        for q in questions:
            start=time.perf_counter()
            result=checked.search_evidence(q["text"],q["metadata"]["paper_ids"])
            ms=(time.perf_counter()-start)*1000
            row=dict(stage=stage,qid=q["_id"],kind=q["metadata"]["question_type"],method=method,
                threshold=t,bonus=b,strategy=result.strategy,milliseconds=ms,
                ids=[d["evidence_id"] for d in result.evidence],no_evidence=result.no_evidence,
                excluded=result.excluded_by_budget,diagnostics=search.last,**metrics(result.evidence,labels[q["_id"]]))
            all_rows.append(row)
            rows.append(row)
            with (out/"runs.jsonl").open("a") as f:
                f.write(json.dumps(row,ensure_ascii=False)+"\n")
            if phase!="pilot" and ("fallback" in result.strategy or "unavailable" in result.strategy):
                raise ValueError("formal LLM condition unavailable; inspect retained log")
        return dict(stage=stage,method=method,threshold=t,bonus=b,**{k:mean(r[k] for r in rows) for k in METRICS})
    grid=[]
    if phase=="test":
        t,b=frozen["threshold"],frozen["bonus"]
    else:
        grid=[batch("threshold",m,t,0.) for m in ("Baseline","Rewrite") for t in (0,.02,.05)]
        t=choose_threshold(grid) if phase=="tune" else 0.
        bonuses=[batch("bonus","Section",t,b) for b in (0,.05,.10)]
        b=choose_bonus(bonuses) if phase=="tune" else .05
        grid.extend(bonuses)
    final=[batch("comparison",m,t,b) for m in METHODS]
    breakdown=[]
    for m in METHODS:
        for kind in ("single","method-comparison","result-comparison"):
            rows=[r for r in all_rows if r["stage"]=="comparison" and r["method"]==m and r["kind"]==kind]
            breakdown.append(dict(method=m,kind=kind,n=len(rows),**{k:mean(r[k] for r in rows) for k in METRICS},
                                  mean_ms=mean(r["milliseconds"] for r in rows)))
    efficiency=[]
    for method in METHODS:
        runs=[r for r in all_rows if r["stage"]=="comparison" and r["method"]==method]
        calls=[c for r in runs for event in r["diagnostics"]["events"] for c in event["calls"]]
        def total(field):
            return sum(c[field] for c in calls) if all(c.get(field) is not None for c in calls) else None
        efficiency.append(dict(method=method,mean_ms=mean(r["milliseconds"] for r in runs),
            max_ms=max(r["milliseconds"] for r in runs),over_3s=sum(r["milliseconds"]>3000 for r in runs),
            rewrite_fallbacks=sum("fallback" in r["strategy"] for r in runs),requests=sum(bool(c.get("request_sent")) for c in calls),
            api_latency_ms=total("latency_ms"),prompt_tokens=total("prompt_tokens"),completion_tokens=total("completion_tokens"),
            estimated_rmb=total("cost_rmb")))
    save(out/"efficiency.json",efficiency)
    save(out/"summary.json",dict(phase=phase,signature=signature,threshold=t,bonus=b,groups=groups,wordings=wordings,
        qrels=digest(qrelfile),queries=digest(data/"queries.jsonl"),python=platform.python_version(),
        index_seconds=search.build_seconds,registered=dict(search.index.counts),indexed=len(search.index.entries),
        runs=len(all_rows),no_positive=sum(not labels[k] for k in qids),results=final))
    for name,records in [("sweep",grid),("by_type",breakdown),("comparison",final)]:
        if records:
            with (out/(name+".csv")).open("w",newline="") as f:
                w=csv.DictWriter(f,fieldnames=list(records[0]));w.writeheader();w.writerows(records)

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--data",type=Path,default=ROOT/"benchmark")
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--phase",choices=("pilot","tune","test"),default="pilot")
    p.add_argument("--freeze",type=Path)
    a=p.parse_args()
    if a.phase=="test" and not a.freeze: p.error("test requires --freeze")
    run(a.data,a.phase,a.out,a.freeze)
