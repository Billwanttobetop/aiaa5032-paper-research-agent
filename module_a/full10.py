"""Read the unchanged Full10 evidence release through its own stdlib SDK."""

from collections import defaultdict
from copy import deepcopy
from itertools import groupby
from pathlib import Path

from paper_agent.contracts import PaperBundle
from .corpus10_full_v1.module_a_sdk import EvidenceStore
from .full10_rows import card_field, cell_point, quote_available, result_row


BUNDLE_DIR = Path(__file__).resolve().parent / "corpus10_full_v1"


class Full10PaperStore:
    def __init__(self):
        self._sdk = EvidenceStore(BUNDLE_DIR)
        self._versions = {pid: "sha256:" + p["document_sha256"] for pid, p in self._sdk.papers.items()}
        self._ids = defaultdict(list)
        self._chunk_parts = {}
        self._value_cells = {}
        for record in self._sdk.results.values():
            for key in record["field_evidence"].get("value", []):
                self._value_cells[key] = record
        for chunk in self._sdk.chunks.values():
            self._index_chunk(chunk)
        for key, source in self._sdk.evidence.items():
            self._ids[source["paper_id"]].append(key)
        for key, figure in self._sdk.figures.items():
            self._ids[figure["paper_id"]].append(key)

    def list_paper_ids(self):
        return self._sdk.list_paper_ids()

    def _index_chunk(self, chunk):
        segments = chunk["source_segments"]
        pages = defaultdict(list)
        for page, group in groupby(segments, key=lambda s: s["location"]["pdf_page"]):
            pages[page].append(list(group))
        for page, groups in pages.items():
            key = chunk["chunk_id"] if len(pages) == 1 else f"{chunk['chunk_id']}::page_{page}"
            self._chunk_parts[key] = (chunk, page, groups, len(pages) == 1)
            self._ids[chunk["paper_id"]].append(key)

    def _chunk(self, key):
        chunk, page, groups, whole = self._chunk_parts[key]
        spans = [s for group in groups for s in group]
        raw = chunk["source_text"]
        text = raw if whole else "\n\n".join(raw[g[0]["chunk_start"]:g[-1]["chunk_end"]] for g in groups)
        sections = chunk["section_path"]
        return {"paper_id": chunk["paper_id"], "evidence_id": key, "chunk_id": chunk["chunk_id"],
                "source_version": self._versions[chunk["paper_id"]], "page": page, "type": "text",
                "source_kind": "chunk", "text": text, "index_text": chunk["index_text"] if whole else
                "\n".join([*sections, text]), "section_path": list(sections), "location": deepcopy(spans[0]["location"]),
                "source_segments": deepcopy(spans)}

    def get_paper(self, paper_id: str) -> PaperBundle:
        reply = self._sdk.get_paper(paper_id)
        if reply["status"] == "failed":
            raise KeyError(paper_id)
        raw = reply["paper"]
        fields = {name: card_field(f, self._sdk.evidence) for name, f in raw["fields"].items()}
        version = self._versions[paper_id]
        card = {**raw, "title": raw["fields"]["title"]["value"], "source_version": version,
                "provider": "module_a_full10", "sdk_status": reply["status"], "fields": fields}
        rows = [result_row(row, version, self._sdk.evidence) for row in reply["results"]]
        # The unranked B starter sees method passages first; an actual retrieval
        # implementation can index every evidence_id (including the page-scoped chunks).
        priority = fields.get("method", {}).get("evidence_ids", [])
        ids = list(dict.fromkeys([*priority, *self._ids[paper_id]]))
        return PaperBundle(card, rows, ids)

    def get_figure(self, evidence_id: str) -> dict:
        fig = self._sdk.figures.get(evidence_id)
        if fig is None:
            if evidence_id in self._sdk.evidence and self._sdk.evidence[evidence_id]["source_kind"] == "figure_region":
                return self.get_evidence(evidence_id)
            if evidence_id in self._chunk_parts or evidence_id in self._sdk.evidence:
                raise ValueError(f"{evidence_id}: expected a figure")
            raise KeyError(evidence_id)
        reply = self._sdk.get_figure(fig["paper_id"], evidence_id)
        record = reply["figure"]
        location = record["source_regions"][0]
        caption = record["caption_source"]
        valid_caption = caption["status"] == "extracted" and caption["evidence_ids"] and all(
            quote_available(self._sdk.evidence.get(i)) for i in caption["evidence_ids"])
        return {**record, "source_version": self._versions[record["paper_id"]], "evidence_id": evidence_id,
                "source_kind": "figure", "type": "figure", "location": location, "page": location["pdf_page"],
                "caption": caption["value"] if valid_caption else None,
                "description": record["generated_description"] if record["status"] == "ok" else None,
                "sdk_status": reply["status"]}

    def get_evidence(self, evidence_id: str) -> dict:
        if evidence_id in self._chunk_parts:
            return self._chunk(evidence_id)
        if evidence_id in self._sdk.figures:
            return self.get_figure(evidence_id)
        reply = self._sdk.get_evidence(evidence_id)
        if reply["status"] == "failed":
            raise KeyError(evidence_id)
        record = reply["evidence"]
        kind = record["source_kind"]
        source_type = {"text": "text", "caption": "text", "table_cell": "table", "figure_region": "figure"}[kind]
        result = {**record, "source_version": self._versions[record["paper_id"]],
                  "page": record["location"]["pdf_page"], "type": source_type, "sdk_status": reply["status"],
                  "text": record["raw_text"] if quote_available(record) else None}
        row = self._value_cells.get(evidence_id)
        if row is not None:
            point = cell_point(row, record)
            result.update(row_header_path=list(row["row_header_path"]), col_header_path=list(row["col_header_path"]))
            if point is not None:
                result["cells"] = {row["result_id"]: point}
        return result
