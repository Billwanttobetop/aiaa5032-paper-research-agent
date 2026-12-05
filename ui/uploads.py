"""上传论文：PDF → 团队契约里的 PaperBundle。

只有文本层（pypdf），不做表格结构抽取：
- 每一页是一个证据，带页码，能回到原文核对；
- 卡片字段由模型从正文抽取，抽不到就留空；
- 结果行 rows 为空——数值比较会由 C 判成 unknown，这是诚实的结果。

上传的文件和抽取结果保存在 data/uploads/，重启后仍在。
"""

from __future__ import annotations

import hashlib
import json
from io import BytesIO
from pathlib import Path

from paper_agent.contracts import PaperBundle

try:                      # pypdf 是可选依赖
    from pypdf import PdfReader
except Exception:         # pragma: no cover
    PdfReader = None

ROOT = Path(__file__).resolve().parents[1]
UPLOAD_DIR = ROOT / "data" / "uploads"
MAX_CHARS = 1800          # 单页保留的字符数（太长会让摘录不可读）


def _snippet(value, pages: list[tuple[int, str]]) -> list[str]:
    """找出逐字包含这个值的页码，找不到就退回前两页。"""
    if isinstance(value, list):
        value = ", ".join(str(v) for v in value)
    text = str(value or "").strip()
    hits = []
    if text:
        probe = text[:80].lower()
        for page, body in pages:
            if probe and probe in body.lower():
                hits.append(page)
                break
        if not hits:                      # 中文标点差异时退回按词找
            words = [w for w in text.split() if len(w) > 4][:5]
            for page, body in pages:
                if words and any(w.lower() in body.lower() for w in words):
                    hits.append(page)
                    break
    if not hits:
        hits = [page for page, _ in pages[:2]]
    return [f"p{page}" for page in hits]


class UploadStore:
    def __init__(self, llm, directory: Path = UPLOAD_DIR) -> None:
        self.llm = llm
        self.dir = directory
        self.dir.mkdir(parents=True, exist_ok=True)
        self._bundles: dict[str, dict] = {}
        self._evidence: dict[str, dict] = {}
        self._load()

    # ------------------------------------------------------------------
    def _load(self) -> None:
        for path in sorted(self.dir.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            self._register(data["bundle"], data["evidence"])

    def _register(self, bundle: dict, evidence: list[dict]) -> None:
        pid = bundle["card"]["paper_id"]
        self._bundles[pid] = bundle
        for record in evidence:
            self._evidence[record["evidence_id"]] = record

    # ------------------------------------------------------------------
    def add_pdf(self, filename: str, data: bytes, paper_id: str | None = None) -> dict:
        if PdfReader is None:
            raise RuntimeError("缺少 pypdf：执行 pip install pypdf，或先把 PDF 放到 data/uploads/")
        sha = hashlib.sha1(data).hexdigest()[:10]
        pid = paper_id or f"upload-{sha}"
        if pid in self._bundles:
            return self.summary(pid)

        reader = PdfReader(BytesIO(data))
        pages: list[tuple[int, str]] = []
        for number, page in enumerate(reader.pages, start=1):
            try:
                text = (page.extract_text() or "").strip()
            except Exception:
                text = ""
            if text:
                pages.append((number, text))
        if not pages:
            raise ValueError("这个 PDF 没有可提取的文本层（可能是扫描件）")

        evidence = [{
            "evidence_id": f"{pid}::p{number}",
            "paper_id": pid,
            "source_version": f"upload-{sha}",
            "page": number,
            "type": "text",
            "source_kind": "page",
            "text": text[:MAX_CHARS],
        } for number, text in pages]

        head = "\n\n".join(text for _, text in pages[:4])
        meta = (reader.metadata or {}) if hasattr(reader, "metadata") else {}
        title = (meta.get("/Title") or "").strip() or pages[0][1].splitlines()[0][:120]
        extracted = self.llm.extract_fields(head) if self.llm.available else {}
        if extracted.get("title"):
            title = str(extracted["title"])[:200]

        def field(value, extra: dict | None = None) -> dict:
            pages_hit = _snippet(value, pages)
            eids = [f"{pid}::{p}" for p in pages_hit]
            if isinstance(value, str):
                quote = value
            elif isinstance(value, list):
                quote = ", ".join(str(v) for v in value)
            elif value is None:
                quote = ""
            else:
                quote = str(value)
            record = {"value": value, "evidence_ids": eids,
                      "quotes": {eid: (quote or self._quote(eid)) for eid in eids},
                      "status": "known" if value else "unknown",
                      "support_status": "located" if value else "missing",
                      "upstream_status": "extracted"}
            if extra:
                record.update(extra)
            return record

        card = {
            "paper_id": pid,
            "title": title,
            "source_version": f"upload-{sha}",
            "provider": "upload",
            "fields": {
                "title": field(title),
                "year": field(extracted.get("year")),
                "research_problem": field(extracted.get("research_problem")),
                "method": field(extracted.get("method")),
                "datasets": field(extracted.get("datasets") or []),
                "metrics": field(extracted.get("metrics") or []),
                "main_results": field(extracted.get("main_results")),
            },
            "result_ids": [],
            "figure_ids": [],
        }
        bundle = {"card": card, "rows": [],
                  "evidence_ids": [record["evidence_id"] for record in evidence]}

        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / f"{pid}.pdf").write_bytes(data)
        (self.dir / f"{pid}.json").write_text(
            json.dumps({"bundle": bundle, "evidence": evidence}, ensure_ascii=False),
            encoding="utf-8")
        self._register(bundle, evidence)
        return self.summary(pid)

    def add_abstract(self, work: dict, source: str = "search") -> dict:
        """没有 PDF 时，用元数据 + 摘要建一篇可引用的论文（第 1 页）。"""
        pid = f"lib-{(work.get('work_id') or 'unknown').lower()}"
        if pid in self._bundles:
            return self.summary(pid)
        abstract = (work.get("abstract") or "").strip()
        text = abstract or (work.get("title") or "") + "（仅元数据，暂无摘要）"
        evidence = [{
            "evidence_id": f"{pid}::p1",
            "paper_id": pid,
            "source_version": f"meta-{(work.get('work_id') or 'x').lower()}",
            "page": 1,
            "type": "text",
            "source_kind": "abstract" if abstract else "metadata",
            "text": text[:MAX_CHARS],
        }]
        def field(value):
            return {"value": value, "evidence_ids": [evidence[0]["evidence_id"]],
                    "quotes": {evidence[0]["evidence_id"]: str(value or "")[:300]},
                    "status": "known" if value else "unknown",
                    "support_status": "located" if value else "missing",
                    "upstream_status": "imported"}
        card = {
            "paper_id": pid,
            "title": work.get("title") or pid,
            "source_version": evidence[0]["source_version"],
            "provider": "library",
            "fields": {
                "title": field(work.get("title")),
                "year": field(work.get("year")),
                "research_problem": field(None),
                "method": field(None),
                "datasets": field([]),
                "metrics": field([]),
                "main_results": field(None),
            },
            "result_ids": [],
            "figure_ids": [],
            "meta": {
                "doi": work.get("doi"), "venue": work.get("venue"),
                "authors": work.get("authors"), "cited_by": work.get("cited_by"),
                "source": source, "oa_url": work.get("oa_url"),
                "landing": work.get("landing"),
            },
        }
        bundle = {"card": card, "rows": [], "evidence_ids": [evidence[0]["evidence_id"]]}
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / f"{pid}.json").write_text(
            json.dumps({"bundle": bundle, "evidence": evidence}, ensure_ascii=False),
            encoding="utf-8")
        self._register(bundle, evidence)
        return self.summary(pid)

    def add_pdf_bytes(self, filename: str, data: bytes, source: str = "search",
                      paper_id: str | None = None) -> dict:
        """下载到的 PDF 走和上传相同的解析路径。"""
        info = self.add_pdf(filename, data, paper_id=paper_id)
        bundle = self._bundles[info["paper_id"]]
        bundle["card"].setdefault("meta", {})["source"] = source
        path = self.dir / f"{info['paper_id']}.json"
        if path.exists():
            data_json = json.loads(path.read_text(encoding="utf-8"))
            data_json["bundle"]["card"] = bundle["card"]
            path.write_text(json.dumps(data_json, ensure_ascii=False), encoding="utf-8")
        return self.summary(info["paper_id"])

    def add_local_text(self, title, text, relative_path, kind="note"):
        """Index local Markdown/text as located fragments, not fictitious PDF pages."""
        digest = hashlib.sha256((relative_path+"\n"+text).encode()).hexdigest()
        pid = "lib-local-"+digest[:16]
        if pid in self: return self.summary(pid)
        if not text.strip(): raise ValueError("这个文件没有可阅读的文字")
        if len(text)>1_000_000: raise ValueError("文本文件过大，请选择 1 MB 以内的文件")
        evidence = [{"evidence_id":f"{pid}::p{i+1}","paper_id":pid,"source_version":"sha256:"+digest,
                     "page":i+1,"type":"text","source_kind":kind,"text":text[start:start+4000]}
                    for i,start in enumerate(range(0,len(text),4000))]
        card = {"paper_id":pid,"title":title,"source_version":"sha256:"+digest,"provider":"local_text",
                "fields":{},"meta":{"local_path":relative_path,"source":kind},"result_ids":[],"figure_ids":[]}
        bundle = {"card":card,"rows":[],"evidence_ids":[e["evidence_id"] for e in evidence]}
        (self.dir/(pid+".json")).write_text(json.dumps({"bundle":bundle,"evidence":evidence},ensure_ascii=False),encoding="utf-8")
        self._register(bundle,evidence)
        return self.summary(pid)

    def pages(self, pid: str) -> list[dict]:
        """按页返回文本，给阅读器用。"""
        bundle = self._bundles[pid]
        pages = {}
        for eid in bundle["evidence_ids"]:
            rec = self._evidence[eid]
            text = rec.get("text") or rec.get("caption") or ""
            pages.setdefault(rec["page"], [])
            if text and text not in pages[rec["page"]]: pages[rec["page"]].append(text)
        return [{"page":p,"text":"\n\n".join(texts)} for p,texts in sorted(pages.items())]

    def _quote(self, evidence_id: str) -> str:
        return (self._evidence.get(evidence_id, {}).get("text") or "")[:300]

    # ------------------------------------------------------------------
    def summary(self, pid: str) -> dict:
        card = self._bundles[pid]["card"]
        fields = card["fields"]
        return {
            "paper_id": pid,
            "title": card["title"],
            "source": (card.get("meta") or {}).get("source", "upload"),
            "pages": len(self._bundles[pid]["evidence_ids"]),
            "method": (fields.get("method") or {}).get("value"),
            "datasets": (fields.get("datasets") or {}).get("value"),
            "metrics": (fields.get("metrics") or {}).get("value"),
            "main_results": (fields.get("main_results") or {}).get("value"),
        }

    def list_papers(self) -> list[dict]:
        return [self.summary(pid) for pid in self._bundles]

    # ---- PaperStore 接口 ---------------------------------------------
    def get_paper(self, paper_id: str) -> PaperBundle:
        data = self._bundles[paper_id]
        return PaperBundle(card=data["card"], rows=[], evidence_ids=data["evidence_ids"])

    def get_evidence(self, evidence_id: str) -> dict:
        return self._evidence[evidence_id]

    def get_figure(self, evidence_id: str) -> dict:
        raise KeyError(evidence_id)

    def __contains__(self, paper_id: str) -> bool:
        return paper_id in self._bundles


class CompositeStore:
    """Full10 在前，上传/库里的论文在后；对上层是同一个 PaperStore。"""

    def __init__(self, base, *stores: UploadStore, dynamic=None) -> None:
        self.base = base
        self.stores = stores
        self.dynamic = dynamic          # 可调用：返回当前项目的 store

    def _all(self):
        stores = list(self.stores)
        if self.dynamic is not None:
            extra = self.dynamic()
            if extra is not None:
                stores.append(extra)
        return stores

    def _owner(self, paper_id: str):
        for store in self._all():
            if paper_id in store:
                return store
        return None

    def get_paper(self, paper_id: str) -> PaperBundle:
        owner = self._owner(paper_id)
        if owner and owner.get_paper(paper_id).card.get("provider") == "module_a_full10":
            return self.base.get_paper(paper_id)
        return owner.get_paper(paper_id) if owner else self.base.get_paper(paper_id)

    def get_evidence(self, evidence_id: str) -> dict:
        head = evidence_id.split("::", 1)[0]
        owner = self._owner(head)
        if owner and owner.get_paper(head).card.get("provider") == "module_a_full10":
            return self.base.get_evidence(evidence_id)
        return owner.get_evidence(evidence_id) if owner else self.base.get_evidence(evidence_id)

    def get_figure(self, evidence_id: str) -> dict:
        return self.base.get_figure(evidence_id)
