"""Exercise the real running service. --live adds external searches/model calls.

Results are dated records, never used as runtime answers or fake live traces.
"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import urllib.request

HERE = Path(__file__).resolve().parent
TEAM = HERE.parent / "team" if (HERE.parent / "team" / "module_a").is_dir() else HERE.parent
sys.path.insert(0, str(TEAM))
from module_d.demo_queries import question


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--live",action="store_true")
    ap.add_argument("--base",default="http://127.0.0.1:8770")
    args = ap.parse_args()
    def api(path, body=None):
        req = urllib.request.Request(args.base+path,
            data=None if body is None else json.dumps(body,ensure_ascii=False).encode(),
            headers={"Content-Type":"application/json"})
        with urllib.request.urlopen(req,timeout=180) as r: return json.load(r)
    previous = api("/api/projects").get("active")
    project = api("/api/projects",{"name":"课堂演示","folder":str(HERE / "课堂项目")})
    pid = project["id"]
    existing_chats = {c["title"]:c["id"] for c in api("/api/chats?project_id="+pid)["chats"]}
    corpus = json.loads((TEAM / "examples/full10.json").read_text())
    cases = {c["id"]:c for c in corpus["cases"]}
    tasks = []
    if args.live:
        tasks.extend([
            ("01_文字找论文","/api/search",{"query":"找几篇 retrieval augmented generation 的相关论文"},"search"),
            ("02_论文找论文","/api/search",{"query":"找与这篇论文相关的 prompt learning 方法","seed_paper_id":"arxiv_2109_01134"},"search"),
            ("03_深度调研","/api/search",{"query":"调研 retrieval augmented generation 的方法分类与评测全貌"},"search"),
        ])
    for name, cid in [("04_图注与引用","caption"),("05_跨论文方法核验","methods"),("06_数值条件核验","base-new")]:
        tasks.append((name,"/api/ask",{"question":question(cases[cid]),"paper_ids":cases[cid]["paper_ids"]},"result"))
    if args.live:
        tasks.append(("07_中文阅读问答","/api/ask",{"question":"这篇综述如何区分 naive RAG 和 advanced RAG？","paper_ids":["lib-w4389984066"]},"result"))
    report = {"started":datetime.now(timezone.utc).isoformat(),"live":args.live,"scenarios":[]}
    destination = HERE / "results" / datetime.now().strftime("%Y%m%d_%H%M%S")
    destination.mkdir(parents=True,exist_ok=True)
    try:
        for name, endpoint, body, kind in tasks:
            print(f"Running {name}...",flush=True)
            try:
                out = api(endpoint,body)
                run = api("/api/tools")["last_run"]
                trace = run.get("trace",[])
                checks = {"same_real_run":out.get("run_id")==run.get("run_id"),
                          "finished":run.get("status")!="running", "bounded_stop":bool(run.get("stop_reason"))}
                if kind=="search":
                    checks.update(results=bool(out.get("results")),
                                  actual_search=any(t["tool"]=="S.search" for t in trace),
                                  model_used=any(t["tool"].startswith("LLM.") and t["status"]=="ok" for t in trace),
                                  within_budget=out["budget"]["queries"]<=out["budget"]["max_queries"])
                    if body.get("seed_paper_id"):
                        checks["seed_read_by_A"] = any(t["tool"]=="A.get_paper" for t in trace)
                else:
                    checks.update(evidence=bool(out.get("sources")),
                                  located_sources=all(s.get("evidence_id") and s.get("page") for s in out.get("sources",[])),
                                  released_B=any(t.get("outputs",{}).get("strategy","").startswith("tfidf_") for t in trace))
                    if name.startswith(("05","06")):
                        checks["C_called"]=any(t["tool"]=="C.compare_papers" for t in trace)
                artifact = {"scenario":name,"request":body,"response":out,"run":run,"checks":checks}
                (destination / (name+".json")).write_text(json.dumps(artifact,ensure_ascii=False,indent=2),encoding="utf-8")
                text = body["query"] if kind=="search" else (body["question"].get("text") if isinstance(body["question"],dict) else body["question"])
                api("/api/chats",{"project_id":pid,"id":existing_chats.get(text[:48]),"messages":[{"role":"user","text":text},
                    {"role":"assistant","text":out.get("answer") or f"找到 {len(out.get('results',[]))} 篇论文", "kind":kind,"payload":out}],
                    "scope":body.get("seed_paper_id") and "related:"+body["seed_paper_id"] or ("@compare" if len(body.get("paper_ids",[]))>1 else (body.get("paper_ids") or [""])[0])})
                report["scenarios"].append({"name":name,"pass":all(checks.values()),"checks":checks,
                    "status":run.get("status"),"stop":run.get("stop_reason"),"seconds":run.get("elapsed"),
                    "modules":list(dict.fromkeys(t.get("module") for t in trace)),"labels":out.get("labels",[])})
                print(json.dumps(report["scenarios"][-1],ensure_ascii=False),flush=True)
            except Exception as exc:
                report["scenarios"].append({"name":name,"pass":False,"error":str(exc)})
                print(f"Failed: {exc}",flush=True)
    finally:
        if previous: api("/api/projects/activate",{"id":previous})
        (destination / "summary.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
        (HERE / "results/latest.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    print(f"Evidence saved: {destination}")
    return 0 if all(s["pass"] for s in report["scenarios"]) else 1


if __name__ == "__main__": raise SystemExit(main())
