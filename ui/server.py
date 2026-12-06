"""团队仓库的网页 UI。

    cd team
    python3 -m ui.server            # 打开 http://127.0.0.1:8770

三个区域：论文问答（Full10 + 上传）、上传 PDF、直接对话。
只用标准库；PDF 解析可选依赖 pypdf（见 requirements.txt）。

接口：
- GET  /api/health
- GET  /api/meta                 论文列表、示例案例、模型状态
- POST /api/ask                  {question, paper_ids, controller}
- POST /api/compare              {question, paper_ids}
- POST /api/upload               {filename, data_b64}
- POST /api/chat                 {messages, paper_id?}
"""

from __future__ import annotations

import argparse
import hashlib
import base64
import json
import sys
import threading
import time
import urllib.parse
import urllib.request
import traceback
import uuid
from copy import deepcopy
from paper_agent.tracing import observe_trace, trace_step
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

if not ((3,10)<=sys.version_info[:2]<=(3,13)):
    raise SystemExit("需要 Python 3.10–3.13；请先用 scripts/bootstrap.sh 建立 Python 3.12 环境。")

import module_b
from module_a import build_store
from module_d import build_fixed_controller
from module_d.demo_queries import question as demo_question
from paper_agent.contracts import SearchResult
from paper_agent.runtime import build_agent

# Only the matching 3.12 runtime may use the legacy local dependency directory.
_DEPS = Path(__file__).resolve().parents[1] / ".deps"
if (_DEPS.exists() and sys.version_info[:2]==(3,12)
        and sys.prefix==getattr(sys,"base_prefix",sys.prefix)):
    sys.path.insert(0, str(_DEPS))

from research import deepseek_search, openalex
from research import service as research_service
from research.review import ResearchReview

from .execution import Execution
from .context import answer_selected, wants_related_papers
from .retrieval import ProjectSearch
from .llm import build_llm
from .projects import ProjectManager, list_dirs
from .uploads import CompositeStore, UploadStore
from .settings import save_api_key
from .presentation import ChinesePresentation

ROOT = Path(__file__).resolve().parents[1]
CORPUS_PATH = ROOT / "examples" / "full10.json"
PAGE = Path(__file__).resolve().parent / "index.html"

CORPUS = json.loads(CORPUS_PATH.read_text(encoding="utf-8"))
INPUTS = {k: v for k, v in CORPUS.items() if k not in ("cases", "gold")}
BASE_STORE = build_store(INPUTS)
LLM = build_llm()
CHINESE = ChinesePresentation(LLM, ROOT/"data/presentation_cache.json")
UPLOADS = UploadStore(LLM)
LIBRARY = UploadStore(LLM, directory=Path(__file__).resolve().parents[1] / "data" / "library")
COMPOSITE = CompositeStore(BASE_STORE, UPLOADS, LIBRARY,
                           dynamic=lambda: PM.active_store())
PM = ProjectManager(ROOT / "data", LLM)

CASES = [{"id": c["id"], "question": demo_question(c), "paper_ids": c["paper_ids"]}
         for c in CORPUS.get("cases", [])]
PAPERS = [{"paper_id": pid, "title": BASE_STORE.get_paper(pid).card.get("title", ""),
           "source": "full10"} for pid in BASE_STORE.list_paper_ids()]

def _search_factory(corpus, store):
    return ProjectSearch(None, store, LLM, ROOT / "data")


AGENTS = {
    "adaptive": build_agent(CORPUS, store_factory=lambda _: COMPOSITE, search_factory=_search_factory),
    "fixed": build_agent(CORPUS, store_factory=lambda _: COMPOSITE,
                         search_factory=_search_factory,
                         controller_factory=build_fixed_controller),
}
LOCK = threading.Lock()

TOOL_SPEC = [
    ("A", "论文解析", "get_paper / get_evidence：卡片、结果行、原文"),
    ("B", "证据检索", "队友 B v2 · TF-IDF / SourceAware"),
    ("C", "比较与核验", "C 框架基线 · 独立队友贡献待核验"),
    ("D", "调度", "选动作、补检、停止；两种实现 adaptive / fixed"),
    ("LLM", "模型", "deepseek-chat：对话与上传字段抽取"),
    ("S", "文献检索", "DeepSeek 官方 Search API：深度判断 + 多轮 + 去重"),
]
STATS = {key: {"calls": 0, "errors": 0, "total_ms": 0.0, "last_ms": None}
         for key, _, _ in TOOL_SPEC}
LAST_RUN = {}
SEARCH_CACHE: dict[str, dict] = {}


def _cache_results(results):
    for item in results:
        SEARCH_CACHE[item["work_id"]] = item
    while len(SEARCH_CACHE) > 500:
        SEARCH_CACHE.pop(next(iter(SEARCH_CACHE)))



def _paper_titles(ids):
    result={}
    for pid in ids:
        try: result[pid]=COMPOSITE.get_paper(pid).card.get("title",pid)
        except KeyError: result[pid]=pid
    return result


def enable_live_queries():
    CHINESE.enabled = LLM.available
    for agent in AGENTS.values():
        agent.search._search.enable_live()


def _research(query, depth="auto", seed_paper_id="", prepare=None, request_id=None):
    """One actual task shared by the chat and demonstration APIs."""
    global LAST_RUN
    with LOCK:
        seed_ids=[seed_paper_id] if seed_paper_id else []
        run_id = _begin_activity("D.start", {"query":query,"seed_paper_id":seed_paper_id})
        state = LAST_RUN
        state.update(question=query, controller="research", request_id=request_id)
        execution = Execution()
        def update(trace):
            events = execution.update(trace)
            state["trace"] = deepcopy(_display_trace(events,query,[seed_paper_id] if seed_paper_id else []))
        with observe_trace(update):
            if prepare: seed_ids=prepare();seed_paper_id=seed_ids[0]
            seed_titles=[]
            for pid in seed_ids:
                with trace_step([], "A.get_paper", paper_id=pid) as event:
                    bundle = COMPOSITE.get_paper(pid)
                    seed_titles.append(bundle.card.get("title", ""))
                    event["outputs"] = {"title":seed_titles[-1],"evidence_count":len(bundle.evidence_ids)}
            seed_title="; ".join(seed_titles)
            review=ResearchReview(BASE_STORE,LLM,ROOT/"data",
                live=AGENTS["adaptive"].search._search.live,fetcher=deepseek_search.fetch,seed_ids=seed_ids,seed_store=COMPOSITE)
            result = research_service.run(query, llm=LLM, depth=depth, seed_title=seed_title,review=review)
            result["presentation_zh"] = CHINESE.build(result)
            result["elapsed"] = round(time.perf_counter()-state["_started"],3)
        _cache_results(result.get("results", []))
        status = "partial" if result["stop_reason"] == "search_error" else "ok"
        if result.get("analysis") and result["analysis"]["coverage"]["needs_more"]: status="partial"
        state.update(status=status, stop_reason=result["stop_reason"],
                     budget={"searches":len(result["trace"]),"rounds":review.rounds}, elapsed=result["elapsed"],
                     result_count=len(result["results"]),error=result.get("error"))
        state["trace"] = _display_trace(execution.events,query,[seed_paper_id] if seed_paper_id else [],
                                        result["elapsed"],result["stop_reason"],state["budget"])
        for step in execution.events:
            key = step["tool"].split(".")[0]
            if key in STATS:
                _bump(key, step.get("elapsed_ms",0),step.get("status")=="ok")
        return {**result, "run_id":run_id, "seed_paper_id":seed_paper_id,"seed_paper_ids":seed_ids,"execution":state["trace"]}


def _bump(key: str, ms: float, ok: bool) -> None:
    row = STATS[key]
    row["calls"] += 1
    row["errors"] += 0 if ok else 1
    row["total_ms"] += float(ms or 0)
    row["last_ms"] = round(float(ms or 0), 1)


def _tools_payload() -> dict:
    tools = []
    for key, name, desc in TOOL_SPEC:
        row = STATS[key]
        if key == "LLM":
            status = "ok" if LLM.available else "未配置"
        else:
            status = "ok"
        tools.append({
            "key": key, "name": name, "desc": desc, "status": status,
            "calls": row["calls"], "errors": row["errors"],
            "avg_ms": round(row["total_ms"] / row["calls"], 1) if row["calls"] else None,
            "last_ms": row["last_ms"],
        })
    scopes={"full10":len(PAPERS),"uploads":len(UPLOADS.list_papers()),"library":len(LIBRARY.list_papers()),
            "project":len(PM.active_store().list_papers()) if PM.active_store() else 0}
    ids=set(p["paper_id"] for p in PAPERS)
    for store in [UPLOADS,LIBRARY]+([PM.active_store()] if PM.active_store() else []):
        ids.update(p["paper_id"] for p in store.list_papers())
    evidence_ids=set(e for pid in ids for e in COMPOSITE.get_paper(pid).evidence_ids)
    return {
        "tools": tools,
        "last_run": {**LAST_RUN, "trace":[{**_attribution(t["tool"],t.get("inputs",{}),t.get("outputs",{})),**t} for t in LAST_RUN.get("trace",[])], **({"elapsed": round(time.perf_counter()-LAST_RUN["_started"],3)} if LAST_RUN.get("status")=="running" and "_started" in LAST_RUN else {})},
        "counts": {
            "papers": len(PAPERS),
            "uploads": len(UPLOADS.list_papers()),
            "evidence":len(evidence_ids),"papers_total":len(ids),"scopes":scopes,
            "model": LLM.model if LLM.available else None,
        },
    }


def _sources(out: dict) -> list[dict]:
    rows = []
    for src in out.get("sources", []):
        text = src.get("text") or src.get("caption") or src.get("description") or ""
        rows.append({
            "evidence_id": src.get("evidence_id"),
            "paper_id": src.get("paper_id"),
            "page": src.get("page"),
            "kind": src.get("source_kind") or src.get("type") or "",
            "text": text[:220],
        })
    return rows


MODULES = {
    "A": {"name":"论文解析与数据", "owner":"Yehang Zhang"},
    "B": {"name":"证据检索", "owner":"Liujun Yang"},
    "C": {"name":"比较与核验", "owner":"框架基线；Jialong 独立贡献待核验"},
    "D": {"name":"编排与集成", "owner":"Guo Xuan"},
}


def _attribution(tool, inputs, outputs):
    key = tool.split(".")[0]
    module = key if key in MODULES else ("D" if key == "S" else "辅助")
    label = MODULES.get(module, {"name":"模型辅助", "owner":"模型服务"})
    action = {"A.get_paper":"读取论文卡片与结果行", "A.get_evidence":"按引用回查原文", "B.search_evidence":"检索支持回答的原文",
              "C.compare_papers":"检查实验条件与可比性", "D.start":"启动任务与调度工具",
              "D.finish":"整理答案并决定停止", "D.retry_search":"限流后等待并重试", "D.read_selected_note":"按选择读取笔记原文", "D.follow_up":"判断缺失并补检", "D.branch":"开启相关检索分支", "D.prepare_query":"提炼论文检索主题", "LLM.generate":"模型生成", "LLM.prepare_query":"模型整理检索词", "D.decide_depth":"判断调研深度", "S.search":"调用外部学术搜索",
              "D.write_report":"综合证据并生成完整说明", "D.present_answer":"生成中文回答与标题译名", "D.check_coverage":"检查证据覆盖与停止条件", "A.fetch_source":"获取论文网页原文", "LLM.align_evidence":"整理带出处的对比字段", "A.upload":"解析上传论文", "A.load_selected":"读取所选文件或笔记", "A.library_import":"导入论文", "LLM.chat":"模型对话"}.get(tool, tool)
    implementation = "D 编排与界面集成"
    if module == "A":
        implementation = ("队友 A · Full10 SDK（259 文件与交付包一致）" if str(inputs.get("paper_id") or inputs.get("evidence_id", "")).startswith("arxiv_") else "D 的本地文件适配；不冒充队友 Full10 解析器")
    elif module == "B":
        strategy = outputs.get("strategy", "")
        implementation = ("队友 B · TF-IDF 检索" if strategy.startswith("tfidf_") else
                          "D 的上传文档检索适配" if strategy=="lexical_upload" else
                          "起步 / 回放检索；本步未使用队友 B 正式排序" if strategy else "检索实现待返回后确认")
    elif module == "C": implementation = "Codex 框架基线（7 文件一致仅核对版本，非独立交付证明）"
    elif module == "辅助": implementation = "模型辅助，不计作 A/B/C 算法贡献"
    return {"module":module, "module_name":label["name"], "owner":label["owner"],
            "action":action, "implementation":implementation}


def _display_trace(trace, question, paper_ids, elapsed=None, stop=None, budget=None):
    start={"tool":"D.start", "status":"ok", "inputs":{"question":question,"paper_ids":paper_ids},
           "outputs":{"purpose":"启动编排，依次调用实际需要的模块"}}
    steps=_trace([start])+_trace(trace)
    if stop is not None:
        steps += _trace([{"tool":"D.finish", "status":"ok", "inputs":{"tool_steps":len(trace)},
                          "outputs":{"stop_reason":stop,"budget":budget or {},"elapsed_seconds":elapsed}}])
    return steps


def _trace(trace: list[dict]) -> list[dict]:
    steps = []
    for event in trace:
        out = event.get("outputs") or {}
        detail = ""
        if event["tool"].startswith("A."):
            detail = (out.get("title", "正在读取…") if event["tool"]=="A.load_selected" else
                      f"笔记片段 {out['page']}" if out.get("page") and out.get("kind") in ("note","document") else
                      f"原文第 {out['page']} 页" if out.get("page") else
                      f"{out.get('evidence_count',len(out.get('evidence_ids',[])))} 条原文记录")
        elif event["tool"].startswith("B."):
            detail = f"{len(out.get('evidence_ids', []))} hits · {out.get('strategy', '')}"
            if out.get("new_evidence") is not None:
                detail += f" · 新增 {out['new_evidence']}"
        elif event["tool"].startswith("C."):
            detail = f"status={out.get('comparison_status', '')}"
        steps.append({**_attribution(event["tool"],event.get("inputs", {}),out), "tool": event["tool"], "status": event.get("status", ""),
                      "detail": detail, "ms": event.get("elapsed_ms"),
                      "inputs": event.get("inputs", {}), "outputs": out,
                      **({"error": event["error"]} if event.get("error") else {})})
    return steps


def _run(controller: str, question, paper_ids: list[str], prepare=None, selected_read=False, request_id=None) -> dict:
    agent = AGENTS[controller]
    global LAST_RUN
    run_id = uuid.uuid4().hex[:12]
    started = time.perf_counter()
    with LOCK:
        state = {"run_id": run_id, "request_id": request_id, "question": question if isinstance(question,str) else question.get("text", ""),
                 "controller": controller, "status": "running", "stop_reason": None,
                 "budget": {}, "elapsed": 0, "trace": _display_trace([],question,paper_ids), "_started": started}
        LAST_RUN = state
        execution = Execution()
        def update(trace):
            trace = execution.update(trace)
            state["trace"] = deepcopy(_display_trace(trace,question,paper_ids))
            state["budget"] = {"searches":sum(t["tool"].startswith("B.") for t in trace),
                               "rounds":sum(t["tool"].startswith("C.") for t in trace)}
        with observe_trace(update):
            if prepare: paper_ids = prepare()
            out = (answer_selected(agent,question,paper_ids) if selected_read
                   else agent.answer_question(question, paper_ids))
            presentation = CHINESE.build(out,_paper_titles(paper_ids),question if isinstance(question,str) else question.get("text",""))
    elapsed = round(time.perf_counter() - started, 3)
    trace = execution.update(out.get("trace", []))
    budget = out.get("budget") or {
        "searches": sum(1 for e in trace if e["tool"].startswith("B.")),
        "rounds": sum(1 for e in trace if e["tool"].startswith("C.")),
    }
    stop_reason = out.get("stop_reason") or ("done" if out["status"] == "ok" else "partial")
    comparison = out.get("comparison") or {}
    table = comparison.get("result_table") or []
    for step in trace:
        key = step["tool"][:1]
        if key in ("A", "B", "C"):
            _bump(key, step.get("elapsed_ms") or 0, step.get("status") == "ok")
    for step in trace:
        if step["tool"].startswith("LLM."):
            _bump("LLM", step.get("elapsed_ms") or 0, step.get("status") == "ok")
    _bump("D", elapsed * 1000, out["status"] in ("ok", "partial"))
    LAST_RUN = {
        "run_id": run_id, "request_id": request_id, "question": question if isinstance(question,str) else question.get("text", ""),
        "controller": controller, "status": out["status"],
        "stop_reason": stop_reason, "budget": budget, "elapsed": elapsed,
        "trace": _display_trace(trace,question,paper_ids,elapsed,stop_reason,budget),
    }
    return {
        "run_id": run_id,
        "controller": controller,
        "status": out["status"],
        "stop_reason": stop_reason,
        "mode": out.get("mode"), "paper_ids":paper_ids,
        "elapsed": elapsed,
        "budget": budget,
        "answer": presentation.get("answer") or out["answer"],
        "answer_original": out["answer"], "presentation_zh":presentation,
        "sources": _sources(out),
        "follow_up_questions": out.get("follow_up_questions", []),
        "trace": _display_trace(trace,question,paper_ids,elapsed,stop_reason,budget),
        "labels": [row.get("label") for row in table],
        "method_table": comparison.get("method_table", []), "result_table":table,
    }


def _begin_activity(tool: str, inputs: dict) -> str:
    global LAST_RUN
    run_id = uuid.uuid4().hex[:12]
    LAST_RUN = {"run_id": run_id, "controller": "activity", "status": "running", "stop_reason": None,
                "budget": {}, "elapsed": 0, "_started": time.perf_counter(),
                "trace": [{"tool": tool, "status": "running", "inputs": inputs, "outputs": {}, "ms": None}]}
    return run_id


def _conversation(question, project_id, keys, request_id=None):
    if not isinstance(question,str) or not question.strip(): raise ValueError("请输入问题")
    items = PM.selected_files(project_id,keys)
    def prepare():
        if PM.active_id != project_id: raise ValueError("项目已切换，请在当前项目重新选择文件")
        ids=[]
        for item in items:
            with trace_step([], "A.load_selected", path=item.get("path"),kind=item["kind"]) as event:
                if item.get("paper_id"): pid=item["paper_id"]
                else: pid=PM.open_library_file(project_id,item["path"])["paper_id"]
                ids.append(pid)
                event["outputs"]={"paper_id":pid,"title":item["title"],"kind":item["kind"]}
        return list(dict.fromkeys(ids))
    if not items:
        return {"kind":"search",**_research(question,request_id=request_id)}
    if wants_related_papers(question) and any(i["kind"]=="PDF" for i in items):
        return {"kind":"search",**_research(question,prepare=prepare,request_id=request_id)}
    return {"kind":"result",**_run("adaptive",question,[],prepare=prepare,selected_read=True,request_id=request_id)}


def _record_activity(tool: str, inputs: dict, outputs: dict, elapsed: float, run_id=None) -> str:
    global LAST_RUN
    run_id = run_id or uuid.uuid4().hex[:12]
    nested = LAST_RUN.get("trace", [])[1:] if LAST_RUN.get("run_id") == run_id else []
    LAST_RUN = {"run_id": run_id, "controller": "activity", "status": "ok",
                "stop_reason": "done", "budget": {}, "elapsed": round(elapsed, 3),
                "trace": [{"tool": tool, "status": "ok", "detail": "操作完成",
                           "ms": round(elapsed * 1000, 3), "inputs": inputs, "outputs": outputs}, *nested]}
    return run_id


def _activity_observer(state):
    first = state["trace"][0]
    execution = Execution()
    def update(trace):
        state["trace"] = [first, *_trace(execution.update(trace))]
    return update


def _download_pdf(url: str, limit: int = 25 * 1024 * 1024) -> bytes | None:
    """只接受真正的 PDF；失败返回 None，不影响入库。"""
    if not url:
        return None
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "paper-research/1.0"})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=30) as resp:
            data = resp.read(limit + 1)
        if len(data) > limit or not data.startswith(b"%PDF"):
            return None
        return data
    except Exception:
        return None


def _import_work(work: dict, source: str = "search", store=None):
    store = store or LIBRARY
    work_id = work.get("work_id") or ""
    if work_id and f"lib-{work_id.lower()}" in store:
        return store.summary(f"lib-{work_id.lower()}"), True
    data = _download_pdf(work.get("oa_url") or "")
    if data:
        info = store.add_pdf_bytes(f"{work_id}.pdf", data, source=source,
                                   paper_id=f"lib-{work_id.lower()}")
        bundle = store._bundles[info["paper_id"]]
        bundle["card"].setdefault("meta", {}).update({
            "doi": work.get("doi"), "venue": work.get("venue"),
            "authors": work.get("authors"), "cited_by": work.get("cited_by"),
            "source": source, "oa_url": work.get("oa_url"),
        })
        return info, True
    # 不是 PDF：用官方 Fetch 取网页正文，存成可引用文档
    try:
        page = deepseek_search.fetch(work.get("oa_url") or "")
        text = page.get("content") or ""
        if text.strip():
            info = store.add_local_text(page.get("title") or work.get("title") or work_id,
                                        text, f"web/{work_id}.md", "web")
            return info, False
    except Exception:
        pass
    return store.add_abstract(work, source=source), False


def _paper_context(paper_id: str, limit: int = 14000) -> str:
    bundle = COMPOSITE.get_paper(paper_id)
    parts = []
    for eid in bundle.evidence_ids[:40]:
        rec = COMPOSITE.get_evidence(eid)
        body = rec.get("text") or rec.get("caption") or ""
        parts.append(f"[第 {rec.get('page')} 页] {body}")
    return "\n\n".join(parts)[:limit]


class Handler(BaseHTTPRequestHandler):
    server_version = "PaperAgentUI/1.1"

    def log_message(self, fmt, *args):
        return

    def _send(self, code, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code, payload) -> None:
        self._send(code, json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(n).decode("utf-8") or "{}")

    def _settings_allowed(self):
        host=self.headers.get("Host","")
        parsed=urllib.parse.urlsplit("http://"+host)
        origin=self.headers.get("Origin")
        return (parsed.hostname in {"127.0.0.1","localhost","::1"}
                and self.headers.get("Sec-Fetch-Site")!="cross-site"
                and (not origin or urllib.parse.urlsplit(origin).netloc==host))

    def do_GET(self):
        raw = self.path
        self.path = raw.split("?", 1)[0]
        self.query = dict(urllib.parse.parse_qsl(raw.split("?", 1)[1])) if "?" in raw else {}
        if self.path in ("/", "/index.html", "/tools"):
            self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
        elif self.path == "/api/health":
            self._json(200, {"ok": True, "application": "aiaa5032-paper-research-agent",
                             "instance": hashlib.sha256(str(ROOT.resolve()).encode()).hexdigest()[:12],
                             "papers": len(PAPERS),
                             "uploads": len(UPLOADS.list_papers()),
                             "cases": len(CASES), "llm": LLM.available})
        elif self.path == "/api/settings":
            if not self._settings_allowed():self._json(403,{"error":"仅允许从本机页面配置"});return
            self._json(200,{"configured":LLM.available,"model":LLM.model,"provider":"deepseek"})
        elif self.path.startswith("/vendor/"):
            vendor_dir=(Path(__file__).resolve().parent/"vendor").resolve()
            try:
                name=urllib.parse.unquote(self.path[len("/vendor/"):])
                path=(vendor_dir/name).resolve()
                allowed=path.is_relative_to(vendor_dir) and path.suffix in {".js",".css",".woff2",".map"}
            except (ValueError,OSError): allowed=False
            if allowed and path.is_file():
                ctype = "application/javascript" if name.endswith(".js") else "application/octet-stream"
                self._send(200, path.read_bytes(), ctype)
            else:
                self._json(404, {"error": "not found"})
        elif self.path == "/api/projects":
            self._json(200, PM.list())
        elif self.path == "/api/fs/list":
            self._json(200, list_dirs(self.query.get("path"), Path.home()))
        elif self.path == "/api/notes":
            try:
                self._json(200, {"notes": PM.notes(),
                                 "project": (PM.active.name if PM.active else None)})
            except ValueError as exc:
                self._json(400, {"error": str(exc)})
        elif self.path.startswith("/api/notes/"):
            name = urllib.parse.unquote(self.path[len("/api/notes/"):])
            try:
                self._json(200, {"name": name, "content": PM.read_note(name)})
            except ValueError as exc:
                self._json(400, {"error": str(exc)})
        elif self.path == "/api/project/files":
            try: self._json(200, PM.library_files(self.query.get("project_id", "")))
            except ValueError as exc: self._json(400, {"error":str(exc)})
        elif self.path == "/api/project/context":
            try: self._json(200, PM.context_files(self.query.get("project_id", "")))
            except ValueError as exc: self._json(400,{"error":str(exc)})
        elif self.path == "/api/project/content":
            try: self._json(200, PM.context_text(self.query.get("project_id", ""),self.query.get("key", "")))
            except ValueError as exc: self._json(400,{"error":str(exc)})
        elif self.path == "/api/chats" or self.path.startswith("/api/chats/"):
            try:
                project_id = self.query.get("project_id", "")
                if self.path == "/api/chats": self._json(200, {"chats": PM.list_chats(project_id)})
                else: self._json(200, PM.read_chat(project_id, self.path[len("/api/chats/"):]))
            except ValueError as exc: self._json(400, {"error":str(exc)})
        elif self.path == "/api/library":
            self._json(200, {"papers": LIBRARY.list_papers()})
        elif self.path.startswith("/api/paper/") and self.path.endswith("/pdf"):
            pid = self.path[len("/api/paper/"):-len("/pdf")].strip("/")
            stores = ([PM.active_store()] if PM.active_store() else []) + [LIBRARY, UPLOADS]
            for store in stores:
                path = store.dir / f"{pid}.pdf"
                if pid in store and path.exists():
                    body = path.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/pdf")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Content-Disposition", f'inline; filename="{pid}.pdf"')
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(body)
                    return
            self._json(404, {"error": f"{pid} 没有 PDF 文件"})
        elif self.path.startswith("/api/paper/") and self.path.endswith("/pages"):
            pid = self.path[len("/api/paper/"):-len("/pages")].strip("/")
            stores = ([PM.active_store()] if PM.active_store() else []) + [LIBRARY, UPLOADS]
            for store in stores:
                if pid in store:
                    has_pdf = (store.dir / f"{pid}.pdf").exists()
                    self._json(200, {"paper_id": pid, "pages": store.pages(pid),
                                     "pdf": has_pdf})
                    return
            self._json(404, {"error": f"没有 {pid} 的全文"})
        elif self.path.startswith("/api/library/") and self.path.endswith("/pages"):
            pid = self.path[len("/api/library/"):-len("/pages")].strip("/")
            try:
                self._json(200, {"paper_id": pid, "pages": LIBRARY.pages(pid)})
            except KeyError:
                self._json(404, {"error": f"库里没有 {pid}"})
        elif self.path == "/api/tools":
            self._json(200, _tools_payload())
        elif self.path == "/api/meta":
            papers = (PAPERS
                      + [{"paper_id": p["paper_id"], "title": p["title"], "source": "upload"}
                         for p in UPLOADS.list_papers()]
                      + [{"paper_id": p["paper_id"], "title": p["title"], "source": "library"}
                         for p in LIBRARY.list_papers()]
                      + [{"paper_id": p["paper_id"], "title": p["title"], "source": "project"}
                         for p in (PM.active_store().list_papers() if PM.active_store() else [])])
            papers = [{**p,"title_zh":CHINESE.title(p["title"])} for p in papers]
            self._json(200, {"papers": papers, "cases": CASES,
                             "controllers": ["adaptive", "fixed"],
                             "uploads": UPLOADS.list_papers(),
                             "library": LIBRARY.list_papers(),
                             "llm": {"available": LLM.available, "model": LLM.model}})
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        global LAST_RUN
        try:
            body = self._body()
            if self.path == "/api/settings":
                if not self._settings_allowed():self._json(403,{"error":"仅允许从本机页面配置"});return
                with LOCK:
                    result=save_api_key(ROOT/".env",body.get("api_key",""))
                    LLM.api_key=body.get("api_key","").strip()
                    enable_live_queries()
                self._json(200,result)
            elif self.path == "/api/conversation":
                self._json(200,_conversation(body.get("question"),body.get("project_id"),body.get("attachments",[]),str(body.get("request_id") or "")[:64]))
            elif self.path == "/api/ask" or self.path == "/api/compare":
                paper_ids = body.get("paper_ids") or []
                question = body.get("question")
                if not paper_ids or question in (None, ""):
                    self._json(400, {"error": "需要 question 和 paper_ids"})
                    return
                if self.path == "/api/ask":
                    self._json(200, _run(body.get("controller", "adaptive"), question, paper_ids))
                else:
                    rows = [_run(name, question, paper_ids) for name in ("fixed", "adaptive")]
                    self._json(200, {"rows": rows})

            elif self.path == "/api/upload":
                filename = str(body.get("filename") or "paper.pdf")
                data = base64.b64decode(body.get("data_b64") or "")
                if not data:
                    self._json(400, {"error": "空文件"})
                    return
                started = time.perf_counter()
                target = PM.active_store() or UPLOADS
                activity_id = _begin_activity("A.upload", {"filename": filename})
                with observe_trace(_activity_observer(LAST_RUN)):
                    info = target.add_pdf(filename, data)
                _bump("A", (time.perf_counter() - started) * 1000, True)
                run_id = _record_activity("A.upload", {"filename": filename}, {"paper_id":info["paper_id"], "pages":info.get("pages")}, time.perf_counter()-started,activity_id)
                self._json(200, {**info, "run_id":run_id})

            elif self.path == "/api/project/files/open":
                info=PM.open_library_file(body.get("project_id"),body.get("path", ""))
                self._json(200,info)
            elif self.path == "/api/chats":
                self._json(200, PM.save_chat(body.get("project_id"), body.get("id"),
                    body.get("messages"), body.get("draft", ""), body.get("scope", ""),body.get("attachments")))
            elif self.path == "/api/projects":
                info = PM.create(str(body.get("name") or ""), str(body.get("folder") or ""))
                self._json(200, info)
            elif self.path == "/api/projects/activate":
                info = PM.activate(str(body.get("id") or ""))
                self._json(200, info)
            elif self.path == "/api/notes":
                info = PM.save_note(str(body.get("name") or ""), str(body.get("content") or ""))
                self._json(200, info)
            elif self.path == "/api/library/import":
                work_id = str(body.get("work_id") or "").strip()
                if not work_id:
                    self._json(400, {"error": "work_id 不能为空"})
                    return
                started = time.perf_counter()
                activity_id = _begin_activity("A.library_import", {"work_id":work_id})
                work = SEARCH_CACHE.get(work_id)
                if work is None:
                    if work_id.upper().startswith("W"):
                        work = openalex.work(work_id)
                    else:
                        raise ValueError("这条搜索结果已过期，请重新检索后再导入")
                target = PM.active_store() or LIBRARY
                info, pdf_ok = _import_work(work, source=str(body.get("source") or "search"),
                                            store=target)
                _bump("A", (time.perf_counter() - started) * 1000, True)
                run_id = _record_activity("A.library_import", {"work_id":work_id}, {"paper_id":info["paper_id"],"pdf":pdf_ok},time.perf_counter()-started,activity_id)
                self._json(200, {**info, "pdf": pdf_ok,"run_id":run_id})

            elif self.path == "/api/search":
                query = str(body.get("query") or "").strip()
                if not query:
                    self._json(400, {"error": "query 不能为空"})
                    return
                seed = str(body.get("seed_paper_id") or "")
                self._json(200, _research(query, body.get("depth", "auto"), seed))

            elif self.path == "/api/chat":
                messages = body.get("messages") or []
                if not isinstance(messages, list) or not messages:
                    self._json(400, {"error": "messages 不能为空"})
                    return
                paper_id = body.get("paper_id") or ""
                if paper_id:
                    text=next((m.get("content","") for m in reversed(messages) if m.get("role")=="user"),"")
                    answer=_run("adaptive",text,[paper_id],selected_read=True)
                    self._json(200,{"reply":answer["answer"],"verified":True,**answer})
                    return
                system = ("你是论文阅读助手。回答要简洁、准确；涉及数字时说明它属于哪张表、哪个设置。"
                          "不知道就直说，不要编造。")
                if paper_id:
                    system += f"\n\n以下是论文原文，回答时优先依据它，并标注页码：\n{_paper_context(paper_id)}"
                payload = [{"role": "system", "content": system}] + messages[-12:]
                started = time.perf_counter()
                activity_id = _begin_activity("LLM.chat", {"paper_id":paper_id,"message_count":len(messages)})
                with observe_trace(_activity_observer(LAST_RUN)):
                    reply = LLM.chat(payload, max_tokens=900)
                _bump("LLM", (time.perf_counter() - started) * 1000, True)
                run_id = _record_activity("LLM.chat", {"paper_id":paper_id,"message_count":len(messages)}, {"model":LLM.model,"reply":reply},time.perf_counter()-started,activity_id)
                self._json(200, {"reply": reply,"verified":False,"notice":"思路讨论，未经过论文证据核验。", "model": LLM.model,"run_id":run_id})
            else:
                self._json(404, {"error": "not found"})
        except Exception as exc:
            # Keep failures visible rather than leaving a previous successful run on screen.
            trace = getattr(exc, "trace", [])
            run_id = _record_activity("request.failed", {"operation": self.path},
                                      {"error_type": type(exc).__name__}, 0)
            LAST_RUN["status"] = "error"
            LAST_RUN["stop_reason"] = "error"
            LAST_RUN["elapsed"] = None
            if trace:
                LAST_RUN["trace"] = _trace(trace)
            else:
                LAST_RUN["trace"][0].update(status="error", ms=None,
                                             error=type(exc).__name__)
            self._json(400 if isinstance(exc, (ValueError, KeyError)) else 500,
                       {"error": str(exc), "run_id": run_id})


    def do_DELETE(self):
        raw = self.path
        self.path = raw.split("?", 1)[0]
        try:
            if self.path.startswith("/api/notes/"):
                PM.delete_note(urllib.parse.unquote(self.path[len("/api/notes/"):]))
                self._json(200, {"ok": True})
            elif self.path.startswith("/api/projects/"):
                PM.remove(self.path[len("/api/projects/"):])
                self._json(200, {"ok": True})
            else:
                self._json(404, {"error": "not found"})
        except Exception as exc:
            self._json(400, {"error": str(exc)})


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()
    enable_live_queries()
    try: srv=ThreadingHTTPServer((args.host,args.port),Handler)
    except OSError: raise SystemExit(f"端口 {args.port} 不可用。请关闭旧服务，或明确指定其他端口。")
    print(f"UI: http://{args.host}:{srv.server_address[1]}", flush=True)
    print(f"    {len(PAPERS)} 篇 Full10 · {len(UPLOADS.list_papers())} 篇上传 · "
          f"{len(CASES)} 个示例", flush=True)
    print(f"    模型：{LLM.model if LLM.available else '未配置（对话与字段抽取不可用）'}", flush=True)
    print("    Ctrl+C 退出", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
