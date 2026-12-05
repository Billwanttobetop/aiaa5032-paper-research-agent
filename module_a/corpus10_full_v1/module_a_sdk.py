"""Zero-dependency Python 3 SDK for AIAA5032 Module A structured evidence bundles.

Requires ONLY the Python standard library (no pip install needed).
Usage for teammates (Modules B, C, D):

    from module_a_sdk import EvidenceStore, configure_default_store, get_paper, get_figure, get_evidence

    configure_default_store("./handoff_sample_v1")
    paper_resp = get_paper("arxiv_2210_10362")
    fig_resp   = get_figure("arxiv_2210_10362", "arxiv_2210_10362::fig_001")
    ev_resp    = get_evidence("arxiv_2210_10362::tab_000::T1::ev_cell_0000")
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any


class EvidenceStore:
    """Read-only (or review-overlaid) store resolving Module A contract deliverables."""

    def __init__(self, bundle_dir: str | Path, *, apply_human_reviews: bool = False) -> None:
        self.bundle_dir = Path(bundle_dir).resolve()
        self.apply_human_reviews = apply_human_reviews

        self.papers: dict[str, dict[str, Any]] = {}
        self.chunks: dict[str, dict[str, Any]] = {}
        self.results: dict[str, dict[str, Any]] = {}
        self.figures: dict[str, dict[str, Any]] = {}
        self.evidence: dict[str, dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        papers_path = self.bundle_dir / "papers.json"
        if papers_path.exists():
            raw_papers = json.loads(papers_path.read_text(encoding="utf-8"))
            items = raw_papers.get("papers", raw_papers) if isinstance(raw_papers, dict) else raw_papers
            for p in items:
                self.papers[p["paper_id"]] = p

        for fname, target, key_field in (
            ("chunks.jsonl", self.chunks, "chunk_id"),
            ("results.jsonl", self.results, "result_id"),
            ("figures.jsonl", self.figures, "figure_id"),
            ("evidence.jsonl", self.evidence, "evidence_id"),
        ):
            fpath = self.bundle_dir / fname
            if fpath.exists():
                for line in fpath.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if line:
                        obj = json.loads(line)
                        target[obj[key_field]] = obj

        if self.apply_human_reviews:
            rev_path = self.bundle_dir / "review_log.jsonl"
            if rev_path.exists():
                for line in rev_path.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    patch = json.loads(line)
                    store = {
                        "paper": self.papers,
                        "result": self.results,
                        "figure": self.figures,
                        "evidence": self.evidence,
                    }.get(patch.get("record_type"))
                    rid = patch.get("record_id")
                    field_path = patch.get("field")
                    if store and rid in store and field_path:
                        rec = copy.deepcopy(store[rid])
                        parts = field_path.split(".")
                        cur = rec
                        for part in parts[:-1]:
                            cur = cur.setdefault(part, {})
                        cur[parts[-1]] = patch.get("after_value")
                        if isinstance(cur, dict) and "review_origin" in cur:
                            cur["review_origin"] = "human"
                        store[rid] = rec

    def list_paper_ids(self) -> list[str]:
        return sorted(self.papers.keys())

    def get_paper(self, paper_id: str) -> dict[str, Any]:
        paper = self.papers.get(paper_id)
        if paper is None:
            return {"status": "failed", "error": f"paper_id {paper_id!r} not found", "paper": None}

        fields = paper.get("fields", {})
        statuses = [f.get("status") for f in fields.values() if isinstance(f, dict)]
        has_partial = any(
            s in ("not_found", "ambiguous", "unreadable", "conflict", "needs_review")
            for s in statuses
        )
        paper_results = [self.results[rid] for rid in paper.get("result_ids", []) if rid in self.results]
        paper_figures = [
            {
                "figure_id": fid,
                "display_label": self.figures[fid].get("display_label"),
                "figure_type": self.figures[fid].get("figure_type"),
                "status": self.figures[fid].get("status"),
            }
            for fid in paper.get("figure_ids", [])
            if fid in self.figures
        ]
        paper_chunks = sorted(cid for cid, c in self.chunks.items() if c.get("paper_id") == paper_id)
        return {
            "status": "partial" if has_partial else "ok",
            "paper": copy.deepcopy(paper),
            "results_count": len(paper_results),
            "results": copy.deepcopy(paper_results),
            "figures_summary": paper_figures,
            "chunk_ids": paper_chunks,
        }

    def get_figure(self, paper_id: str, figure_id: str) -> dict[str, Any]:
        fig = self.figures.get(figure_id)
        if fig is None or fig.get("paper_id") != paper_id:
            return {
                "status": "failed",
                "error": f"figure_id {figure_id!r} for paper {paper_id!r} not found",
                "figure": None,
            }
        f_status = fig.get("status", "ok")
        api_status = "failed" if f_status == "failed" else ("partial" if f_status in ("partial", "needs_review") else "ok")
        fig_copy = copy.deepcopy(fig)
        for asset in fig_copy.get("image_assets") or []:
            raw_p = Path(asset.get("path", ""))
            asset["resolved_path"] = str(raw_p if raw_p.is_absolute() else (self.bundle_dir / raw_p).resolve())
        return {
            "status": api_status,
            "figure": fig_copy,
            "resolved_evidence": [
                copy.deepcopy(self.evidence[eid])
                for eid in (
                    list(fig.get("caption_source", {}).get("evidence_ids", []))
                    + list(fig.get("body_evidence_ids", []))
                )
                if eid in self.evidence
            ],
        }

    def get_evidence(self, evidence_id: str) -> dict[str, Any]:
        ev = self.evidence.get(evidence_id)
        if ev is None:
            return {"status": "failed", "error": f"evidence_id {evidence_id!r} not found", "evidence": None}
        loc = ev.get("location", {})
        missing_geom = bool(loc.get("missing_geometry")) or (loc.get("bbox") is None)
        not_aligned = ev.get("alignment_status") == "not_found"
        cid = ev.get("chunk_id")
        chunk_ctx = None
        if cid and cid in self.chunks:
            chk = self.chunks[cid]
            chunk_ctx = {
                "chunk_id": cid,
                "section_path": chk.get("section_path", []),
                "source_text": chk.get("source_text"),
            }
        return {
            "status": "partial" if (missing_geom or not_aligned) else "ok",
            "evidence": copy.deepcopy(ev),
            "chunk_context": chunk_ctx,
        }


_DEFAULT_STORE: EvidenceStore | None = None


def configure_default_store(bundle_dir: str | Path, *, apply_human_reviews: bool = False) -> EvidenceStore:
    global _DEFAULT_STORE
    _DEFAULT_STORE = EvidenceStore(bundle_dir, apply_human_reviews=apply_human_reviews)
    return _DEFAULT_STORE


def get_paper(paper_id: str, *, store: EvidenceStore | None = None) -> dict[str, Any]:
    target = store or _DEFAULT_STORE
    if target is None:
        raise RuntimeError("Call configure_default_store(bundle_dir) first.")
    return target.get_paper(paper_id)


def get_figure(paper_id: str, figure_id: str, *, store: EvidenceStore | None = None) -> dict[str, Any]:
    target = store or _DEFAULT_STORE
    if target is None:
        raise RuntimeError("Call configure_default_store(bundle_dir) first.")
    return target.get_figure(paper_id, figure_id)


def get_evidence(evidence_id: str, *, store: EvidenceStore | None = None) -> dict[str, Any]:
    target = store or _DEFAULT_STORE
    if target is None:
        raise RuntimeError("Call configure_default_store(bundle_dir) first.")
    return target.get_evidence(evidence_id)
