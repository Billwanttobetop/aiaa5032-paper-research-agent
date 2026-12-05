"""D connects discovered papers to A's store contract, released B, and baseline C.

The Full10 SDK is used only for exact corpus matches. New web material is an
explicit D document adapter; logical text positions are never called PDF pages.
"""
from copy import deepcopy
import hashlib
from itertools import combinations
from pathlib import Path
import re

from module_c import compare_papers
from module_c.model import ModelClient, ModelError
from paper_agent.contracts import PaperBundle
from paper_agent.runtime import build_agent
from paper_agent.tracing import trace_step, PipelineError
from ui.retrieval import ProjectSearch


FIELDS=["research_problem","method"]


class ReviewModel(ModelClient):
    def complete(self,system,payload):
        if len(self.calls)>=4: raise ModelError("Research review model-call budget reached")
        try:
            with trace_step([],"LLM.align_evidence",model=self.model) as event:
                payload=deepcopy(payload)
                if "evidence" in payload:
                    payload["cards"]=[{k:c[k] for k in ("paper_id","source_version","title","fields") if k in c} for c in payload.get("cards",[])]
                    payload["evidence"]=[{k:(v[:4000] if k in {"text","caption","description"} and isinstance(v,str) else v)
                        for k,v in e.items() if k in {"evidence_id","paper_id","source_version","type","page","text","caption","description","source_kind"}}
                        for e in payload["evidence"][:16]]
                result=super().complete(system,payload)
                event["outputs"]={"model":self.model,"latest_line":
                    f"Returned {len(result.get('cells',result.get('claims',[])))} source-linked comparison entries",
                    "usage":{k:self.calls[-1].get(k) for k in ("prompt_tokens","completion_tokens","cost_rmb")}}
                return result
        except PipelineError as exc:
            if isinstance(exc.__cause__,ModelError): raise exc.__cause__
            raise


class ReviewStore:
    def __init__(self,base): self.base,self.bundles,self.evidence=base,{},{}
    def get_paper(self,pid): return self.bundles[pid] if pid in self.bundles else self.base.get_paper(pid)
    def get_evidence(self,eid): return self.evidence[eid] if eid in self.evidence else self.base.get_evidence(eid)
    def get_figure(self,eid): return self.base.get_figure(eid)


class ResearchReview:
    max_papers=4
    max_rounds=2
    def __init__(self,base,llm,data_dir,*,live=False,fetcher=None,model=None,seed_ids=None,seed_store=None):
        self.store,self.llm,self.live=ReviewStore(base),llm,live
        self.fetcher=fetcher if live else None
        self.fetches,self.rounds=0,0
        self.documents={}
        self.lookup={re.sub(r"\W+","",base.get_paper(p).card["title"]).casefold():p for p in base.list_paper_ids()}
        self.model=model
        if model is None and live and getattr(llm,"available",False):
            self.model=ReviewModel(llm.base_url,llm.model,llm.api_key,max_tokens=2400,timeout=25)
        def factory(config,store):
            engine=ProjectSearch(None,store,llm,Path(data_dir))
            if live:engine.enable_live()
            return engine
        def compare(q,cards,evidence,rows):
            active=self.model if self.model is not None and len(getattr(self.model,"calls",[]))<4 else None
            return compare_papers(q,cards,evidence,rows,model=active)
        self.agent=build_agent({"provider":"module_a_full10"},store_factory=lambda _:self.store,
                               search_factory=factory,compare=compare)
        self.last=None
        for pid in (seed_ids or [])[:self.max_papers]:
            bundle=(seed_store or base).get_paper(pid)
            if bundle.card.get("provider")=="module_a_full10":
                self._document({"work_id":pid,"title":bundle.card["title"]})
            else:
                self.store.bundles[pid]=bundle
                self.store.evidence.update({e:(seed_store or base).get_evidence(e) for e in bundle.evidence_ids})
                self.documents[pid]={"paper_id":pid,"work_id":pid,"title":bundle.card["title"],"url":"","scope":"selected_document"}

    def _document(self,item):
        key=item.get("work_id") or item.get("doi") or item.get("title","")
        if key in self.documents:return self.documents[key]
        title=item.get("title","")
        match=self.lookup.get(re.sub(r"\W+","",title).casefold())
        url=item.get("landing") or item.get("oa_url") or ("https://doi.org/"+item["doi"] if item.get("doi") else "")
        if not match:
            match=next((p for p in self.lookup.values() if p.replace("arxiv_","").replace("_",".") in url),None)
        if match:
            pid,scope=match,"full10"
        else:
            text=(item.get("abstract") or "").strip()
            scope="search_excerpt" if item.get("engine")=="deepseek" else "abstract"
            if self.fetcher and self.fetches<self.max_papers and url:
                self.fetches+=1
                try:
                    with trace_step([],"A.fetch_source",url=url) as event:
                        fetched=self.fetcher(url);body=(fetched.get("content") or "")[:16000]
                        event["outputs"]={"characters":len(body),"scope":"web_text","provider":"D document adapter"}
                    if body:text,scope=body,"web_text"
                except RuntimeError: pass
            digest=hashlib.sha256((url+title+text).encode()).hexdigest()
            pid="research-"+digest[:16]
            evidence=[{"evidence_id":f"{pid}::text_{n+1}","paper_id":pid,"source_version":"sha256:"+digest,
                       "type":"text","source_kind":scope,"document_scope":scope,"source_url":url,
                       "page":n+1,"text":text[i:i+4000]}
                      for n,i in enumerate(range(0,min(len(text),16000),4000))]
            card={"paper_id":pid,"title":title,"source_version":"sha256:"+digest,
                  "provider":"research_adapter","fields":{},"meta":{"source_url":url,"scope":scope}}
            self.store.bundles[pid]=PaperBundle(card,[],[e["evidence_id"] for e in evidence])
            self.store.evidence.update({e["evidence_id"]:e for e in evidence})
            if not evidence:scope="metadata"
        document={"paper_id":pid,"work_id":key,"title":title,"url":url,"scope":scope}
        if any(d["paper_id"]==pid for d in self.documents.values()):return next(d for d in self.documents.values() if d["paper_id"]==pid)
        with trace_step([],"A.get_paper",paper_id=pid) as event:
            bundle=self.store.get_paper(pid)
            event["outputs"]={"title":title,"evidence_count":len(bundle.evidence_ids),"scope":scope,
                              "provider":bundle.card.get("provider"),"row_count":len(bundle.rows)}
        self.documents[key]=document
        return document

    def __call__(self,items,query,depth):
        if self.rounds>=self.max_rounds:return self.last
        self.rounds+=1
        # Two documents first; a C-driven follow-up can add two new candidates.
        allowance=min(2,self.max_papers-len(self.documents))
        for item in items:
            key=item.get("work_id") or item.get("doi") or item.get("title","")
            if key not in self.documents and allowance:
                before=len(self.documents);self._document(item)
                if len(self.documents)>before:allowance-=1
        docs=list(self.documents.values())
        eligible=[d["paper_id"] for d in docs if d["scope"] in {"full10","abstract","web_text","selected_document"}]
        if eligible:
            run=self.agent.answer_question({"text":query,"kind":"method","fields":FIELDS},eligible)
            comp=run.get("comparison") or {}
        else:run={"status":"partial","sources":[],"follow_up_questions":[]};comp={}
        cells=comp.get("method_table",[])
        known={(r["paper_id"],r["field"]):r for r in cells if r.get("status")=="known"}
        relationships=[]
        for left,right in combinations(docs,2):
            aligned=[f for f in FIELDS if (left["paper_id"],f) in known and (right["paper_id"],f) in known]
            relationships.append({"left":left["paper_id"],"right":right["paper_id"],"fields":aligned,
                                  "status":"supported" if len(aligned)==len(FIELDS) else "insufficient_evidence",
                                  "evidence_ids":list(dict.fromkeys(e for d in (left,right) for f in aligned
                                      for e in known[(d["paper_id"],f)]["evidence_ids"]))})
        complete=sum(all((d["paper_id"],f) in known for f in FIELDS) for d in docs)
        target=3 if depth=="deep" else 2
        missing=[{"paper_id":r["paper_id"],"field":r["field"]} for r in cells if r.get("status")!="known"]
        sources=[]
        for s in run.get("sources",[]):
            scope=s.get("document_scope","full10")
            sources.append({"evidence_id":s["evidence_id"],"paper_id":s["paper_id"],
                            "page":s["page"] if scope=="full10" else None,"document_position":s["page"],
                            "scope":scope,"url":s.get("source_url"),
                            "text":(s.get("text") or s.get("caption") or s.get("description") or "")[:300]})
        coverage={"complete_papers":complete,"target":target,"reviewed_papers":len(docs),
                  "needs_more":complete<target,"review_rounds":self.rounds,"model_calls":len(getattr(self.model,"calls",[]))}
        with trace_step([],"D.check_coverage",reviewed=len(docs),comparison_status=run["status"]) as event:
            event["outputs"]={**coverage,"reason":"Evidence coverage is sufficient" if complete>=target else
                              "C found missing problem/method evidence; expand within the remaining budget"}
        self.last={"papers":deepcopy(docs),"method_table":cells,"relationships":relationships,"sources":sources,
                   "status":run["status"],"coverage":coverage,"missing":missing,
                   "follow_up_questions":run.get("follow_up_questions",[]),
                   "comparison_note":"Problem/method alignment only; no citation, causality or numeric superiority is inferred."}
        return self.last
